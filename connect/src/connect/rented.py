"""What every place that rents machines shares: its commands, deadlines, costs, and waiting for a model.

A new one is a subclass of Rented that fills in the methods under "What each has to do", as ec2.py does.
No machine may be left without a deadline, which the provider keeps, so it holds whatever happens here.
"""

import argparse
import re
import signal
import sys
import time
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, NamedTuple, Protocol
from urllib.parse import urlsplit

from connect.background import Background
from connect.catalog import served
from connect.place import Up
from connect.progress import Working, working
from connect.serving import serving

MAX_HOURS = 12
HOURS = 4  # unless asked for more or less

HELP = f"""\
ai {{name}}: more about {{what}} that `ai start` rented.

Usage:
  ai {{name}} status           its size, cost and deadline
  ai {{name}} extend <n>       n more hours, up to {MAX_HOURS} from now
  ai {{name}} shell            a terminal on the machine

`ai start <model> --on {{name}}` rents one, for at most {HOURS} hours unless you say --hours, and `ai stop`
deletes it. It's the cheapest that can run the model. It's also deleted at its deadline, or after 30
minutes without use, even if this computer is off.
"""


class RentError(RuntimeError):
    pass


class NothingRented(RentError):
    """The provider refused to start a machine, so there's nothing to delete."""


class Size(NamedTuple):
    type: str  # the provider's name for it
    gpu_memory: int  # GB
    memory: int  # GB
    cents: int  # an hour


class Machine(NamedTuple):
    id: str
    type: str
    model: str
    started: str  # when, in ISO 8601


class Connection(Protocol):
    """Makes the machine's port 8000 a port here, until it's closed."""

    ended: str  # why it stopped for good, or nothing while it works

    def close(self) -> None: ...


DELETED = "the machine has been deleted"  # an `ended`
LEAST = 0.5  # hours that are worth renting for: up to 20 minutes of it goes on starting


class Rented(ABC):
    """A Place (place.py), for one provider."""

    name: str  # its backend in config.toml, and its command
    what: str  # what it rents, such as "an AWS machine"
    company: str  # such as "AWS"
    sizes: list[Size]  # cheapest first

    # --- What each has to do. A problem is a RentError

    @abstractmethod
    def machines(self) -> list[Machine]:
        """The rented machines. There should be one at most, but two terminals can each rent one at the
        same moment. It's an error if the provider can't be asked."""

    @abstractmethod
    def start(self, model: str, size: Size, serving: str) -> Machine:
        """Rent a machine that serves the model as serving.py says, and deletes itself after 30 minutes
        without use."""

    @abstractmethod
    def delete(self, machines: list[Machine]) -> None:
        """Delete them, and nothing else."""

    @abstractmethod
    def deadline(self, machine: Machine) -> float | None:
        """When the provider deletes it whatever happens, in seconds since 1970."""

    @abstractmethod
    def set_deadline(self, machine: Machine, deadline: float) -> None: ...

    @abstractmethod
    def connect(self, machine: Machine, port: int) -> Connection:
        """Connect a port here to it, privately. It may still be starting."""

    @abstractmethod
    def stage(self, machine: Machine) -> str:
        """What it last said it's doing (the "stage:" lines of servers/gpu.sh), or nothing."""

    @abstractmethod
    def shell(self, machine: Machine) -> None:
        """Open a terminal on it."""

    def check_tools(self) -> None:  # noqa: B027 (optional)
        """An error if something that connecting needs isn't installed."""

    def notes(self) -> None:  # noqa: B027 (optional)
        """Print what else is running there, for `status`."""

    @property
    def background(self) -> Background:
        return Background(self.name)

    # --- What place.py asks for

    def main(self, catalog: dict[str, Any], arguments: list[str]) -> int:
        if not arguments or arguments[0] in ("help", "-h", "--help"):
            print(HELP.format(name=self.name, what=self.what), end="")
            return 0 if arguments else 2
        ai = f"ai {self.name}"
        parser = argparse.ArgumentParser(prog=ai, usage=f"{ai} <command> (see `{ai} help`)")
        commands = parser.add_subparsers(dest="command", required=True)
        commands.add_parser("extend", usage=f"{ai} extend <hours>").add_argument("hours", type=_hours)
        for name in ("status", "shell", "hold"):
            commands.add_parser(name)
        args = parser.parse_args(arguments)

        _end_cleanly()
        try:
            match args.command:
                case "extend":
                    for machine in self._need_machines():
                        self._extend(machine, args.hours)
                case "status":
                    self._status(self._address(catalog))
                case "shell":
                    self.check_tools()
                    self.shell(self._need_machines()[0])
                case "hold":  # what background.py runs, so not in the help
                    self._hold(self._address(catalog))
        except (RentError, ValueError) as error:
            print(f"{ai}: {error}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            return 130
        return 0

    def begin(
        self, catalog: dict[str, Any], model: str, hours: float | None = None, most: float | None = None
    ) -> None:
        """`most` dollars set the deadline too: the provider then deletes it before it can cost more."""
        _end_cleanly()
        machine = next((m for m in self.machines() if m.model == model), None)
        if not machine:
            self.check_tools()
            size = self._size_for(model, catalog["models"][model]["run"])
            hours = hours or HOURS
            if most is not None:
                hours = min(hours, most * 100 / size.cents)
                needed = max(LEAST, catalog["models"][model]["run"].get("hours", 0))
                if hours < needed:
                    least = self._dollars(size.type, needed)
                    raise RentError(f"${most:.2f} is too little for {model}: it needs at least {least}")
            machine = self._launch(model, size, serving(catalog, model), hours)
        self._attach(catalog, machine)

    def now(self, catalog: dict[str, Any], certain: bool = False) -> Up | None:
        known = self.background.noted()
        if not self.background.is_open():  # which would have noticed that the machine is gone
            try:
                machine = next(iter(self.machines()), None)
            except RentError:
                if certain:
                    raise
            else:
                if not machine:
                    self.background.forget()
                    return None
                if known.get("id") != machine.id:
                    self._note(machine)
                known = self.background.noted()
        if not known:
            return None
        return Up(known["model"], known["model"] in served(self._address(catalog)), self.so_far())

    def fits(self, needs: dict[str, Any]) -> bool:
        return bool(needs.get("gpu_memory")) and self._smallest(needs) is not None

    def price(self, needs: dict[str, Any]) -> str:
        size = self._smallest(needs)
        return f"{self._dollars(size.type, 1)} an hour" if size else ""

    def about(self) -> tuple[str, str]:
        return f"rented ({self.company})", "5-20 min wait"

    def so_far(self) -> str:
        """From what this computer remembers, so that it takes no time."""
        if not (known := self.background.noted()):
            return ""
        spent, hour = (self._dollars(known["type"], hours) for hours in (_hours_since(known["started"]), 1))
        return f"{spent} so far ({hour} an hour)"

    # --- Sizes and costs

    def _smallest(self, needs: dict[str, Any]) -> Size | None:
        big_enough = (
            size
            for size in self.sizes
            if size.gpu_memory >= needs["gpu_memory"] and size.memory >= needs.get("memory", 0)
        )
        return next(big_enough, None)

    def _size_for(self, model: str, needs: dict[str, Any]) -> Size:
        if size := self._smallest(needs):
            return size
        raise RentError(f"{model} needs a bigger machine than any listed in {self.name}.py")

    def _dollars(self, machine_type: str, hours: float) -> str:
        for size in self.sizes:
            if size.type == machine_type:
                return f"${hours * size.cents / 100:.2f}"
        raise RentError(f"no price for {machine_type}")

    def _cost(self, machine: Machine) -> str:
        """How long it has been running, and roughly what that has cost."""
        hours = _hours_since(machine.started)
        return f"{_minutes(hours * 3600)}, about {self._dollars(machine.type, hours)}"

    # --- Starting and deleting it

    def _launch(self, model: str, size: Size, how: str, hours: float) -> Machine:
        if running := self.machines():
            raise RentError(f"one is already running ({running[0].id}, with {running[0].model}): ai stop")
        rate = self._dollars(size.type, 1)
        print(f"Renting a {size.type} ({size.gpu_memory} GB GPU, {rate} an hour).", flush=True)
        machine = None
        try:  # until its deadline is set, anything that goes wrong (or Ctrl-C) deletes the machine
            machine = self.start(model, size, how)
            most = f"at most about {self._dollars(size.type, hours)} for {hours:.3g} h"
            print(f"Started {machine.id} ({size.type}) for {model}: {most}.", flush=True)
            self._set_deadline(machine, time.time() + hours * 3600)
            self._note(machine)
        except BaseException as error:
            self._delete_unprotected(machine, rented=not isinstance(error, NothingRented))
            raise
        return machine

    def _delete_unprotected(self, machine: Machine | None, rented: bool) -> None:
        for stop in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            signal.signal(stop, signal.SIG_IGN)  # nothing may interrupt this, here or in a command it runs
        try:
            # Unless the provider said no, it may have started one, and can take a moment to list it.
            for attempt in range(4 if rented else 0):
                if attempt:
                    time.sleep(5)
                # Not one that another terminal rented: that has its deadline.
                found = [machine] if machine else [m for m in self.machines() if not self.deadline(m)]
                if found:
                    print(f"ai {self.name}: that didn't finish, so deleting the machine", file=sys.stderr)
                    self.delete(found)
                    return
        except RentError as error:
            which = machine.id if machine else "any machine that was started"
            print(
                f"ai {self.name}: COULDN'T DELETE {which}: check the provider's console. {error}",
                file=sys.stderr,
            )

    def end(self, catalog: dict[str, Any]) -> None:
        problems = []
        for machine in self.machines():
            try:
                self.delete([machine])
                self.background.close()
                self.background.forget()
                print(f"Deleted {machine.id}. It ran {machine.model} for {self._cost(machine)}.")
            except RentError as error:
                problems.append(f"COULDN'T DELETE {machine.id}: {error}")
        if problems:
            raise RentError("\n".join(problems))

    def _need_machines(self) -> list[Machine]:
        if machines := self.machines():
            return machines
        raise RentError("no GPU machine is running")

    # --- Its deadline

    def _set_deadline(self, machine: Machine, deadline: float) -> None:
        self.set_deadline(machine, deadline)
        print(f"It will be deleted at {_clock(deadline)}, or after 30 minutes without use.", flush=True)

    def _extend(self, machine: Machine, hours: int) -> None:
        now = time.time()
        deadline = (self.deadline(machine) or now) + hours * 3600
        if deadline > now + MAX_HOURS * 3600:
            raise RentError(f"that's more than {MAX_HOURS} hours from now")
        print(f"{hours} more h: at most about {self._dollars(machine.type, hours)} more.")
        self._set_deadline(machine, deadline)

    def _status(self, address: str) -> None:
        self.notes()
        machines = self.machines()
        if not machines:
            print("No GPU machine is running.")
        unprotected = []
        for machine in machines:
            if not (deadline := self.deadline(machine)):
                unprotected.append(machine.id)
                continue
            until = f"until {_clock(deadline)}, or 30 minutes without use"
            print(f"{machine.id} ({machine.type}) is running {machine.model} {until}.")
            print(f"So far: {self._cost(machine)}, at {self._dollars(machine.type, 1)} an hour.")
            if machine.model in served(address):
                print(f"Connected: {address}")
            else:
                print(f"Not connected from here, or still loading: ai start {machine.model}")
        if len(machines) > 1:
            print(f"That's {len(machines)} machines, and you're paying for each: ai stop deletes them all.")
        if unprotected:
            which = " and ".join(unprotected)
            raise RentError(f"{which} is running WITHOUT a deadline: ai {self.name} extend <n>, or ai stop")

    # --- Connecting to it

    def _address(self, catalog: dict[str, Any]) -> str:
        return catalog["backends"][self.name]["base_url"]

    def _note(self, machine: Machine) -> None:
        self.background.note(**machine._asdict())

    def _protect(self, machine: Machine) -> None:
        if not self.deadline(machine):  # this computer stopped between renting it and setting one
            print(f"{machine.id} has no deadline, so it gets one: {HOURS} hours from now.")
            self._set_deadline(machine, time.time() + HOURS * 3600)

    def _attach(self, catalog: dict[str, Any], machine: Machine) -> None:
        """Connect in the background, and wait until the model answers. Ctrl-C only stops the waiting."""
        address = self._address(catalog)
        if self.background.is_open() and machine.model in served(address):
            return
        self.check_tools()
        self._protect(machine)
        self._note(machine)
        self.background.open()
        began = time.time()
        try:
            with working(f"Starting {machine.model}. Ctrl-C leaves it to start by itself") as line:
                self._wait_until_ready(self.background, machine, address, line)
        except KeyboardInterrupt:
            print(f"{machine.model} is still starting. `ai` comes back to it.", file=sys.stderr)
            raise
        print(f"{machine.model} is up, after {_minutes(time.time() - began)}.", file=sys.stderr)

    def _hold(self, address: str) -> None:
        """Keep the connection open until the machine is gone."""
        machine = self._need_machines()[0]
        with self.background.held() as mine:
            if not mine:
                return
            connection = self.connect(machine, urlsplit(address).port or 80)
            try:
                while not connection.ended:
                    time.sleep(1)
                if connection.ended == DELETED:
                    self.background.forget()
                raise RentError(connection.ended)
            finally:
                connection.close()

    def _wait_until_ready(
        self, connection: Background, machine: Machine, address: str, line: Working
    ) -> None:
        shown, unreachable, checks = "", 0, 0
        while machine.model not in served(address):
            if why := connection.ended:
                raise RentError(why)
            if checks % 6 == 0:  # every 30 seconds
                stage = self.stage(machine)
                if stage and stage != shown:
                    line.say(f"{datetime.now():%H:%M} {stage}")
                    shown = stage
                # Not on the first look: it may have been fixed since, and it's only just connecting.
                if stage.startswith("FAILED") and checks:
                    raise RentError(
                        f"the model didn't start. To look: ai {self.name} shell. To delete it: ai stop"
                    )
                unreachable += stage == "model ready"
                if unreachable == 5:
                    raise RentError(
                        "the model is ready, but the tunnel isn't getting through."
                        f" Try: ai start {machine.model}"
                    )
            checks += 1
            time.sleep(5)


def _end_cleanly() -> None:
    """A closed terminal or a `kill` ends this like any error, so everything is still cleaned up."""
    for stop in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(stop, lambda *_: sys.exit(1))


def _hours(text: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]?", text) or int(text) > MAX_HOURS:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_HOURS}")
    return int(text)


def _hours_since(started: str) -> float:
    return (time.time() - datetime.fromisoformat(started).timestamp()) / 3600


def _clock(moment: float) -> str:
    return f"{datetime.fromtimestamp(moment):%a %H:%M}"


def _minutes(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"
