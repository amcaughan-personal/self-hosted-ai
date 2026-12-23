"""`ai ec2`: the `ec2` backend on a rented AWS machine, serving one model with servers/vllm.sh.

It has no open ports: a Session Manager tunnel makes it the backend's address in config.toml.
No machine may be left without a deadline, a timer in AWS that deletes it whatever happens here.
Uses the `aws` command, which already knows how you sign in.
"""

import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from connect.catalog import served
from connect.place import ask, example, run_agent
from connect.serving import serving

SERVERS = Path(__file__).parents[3] / "servers"
REGION = "us-east-2"
NAME = "self-hosted-ai-gpu"  # the launch template, the machine's Name tag and its role
STOP = f"{NAME}-stop"  # the role that timers use, and how the name of each one begins
FIND_SAVER = (  # the machine that servers/models.sh rents
    *("ec2", "describe-instances", "--query", "Reservations[].Instances[].InstanceId", "--output", "text"),
    *("--filters", "Name=tag:Name,Values=self-hosted-ai-model-saver"),
    "Name=instance-state-name,Values=pending,running,stopping,stopped",
)
MAX_HOURS = 12
HOURS = 4  # unless asked for more or less

HELP = f"""\
ai ec2: rent an AWS machine with a GPU, to run one of our own models.

Usage:
  ai ec2 up <model> [--hours <n>] [-- <agent>...]
                          rent one for at most n hours (default {HOURS}) and connect. With an agent, start
                          it on the model, in this folder, once it's ready
  ai ec2 connect [-- <agent>...]    connect again to the one that's running
  ai ec2 extend <n>       n more hours, up to {MAX_HOURS} from now
  ai ec2 status           is one running, and until when?
  ai ec2 shell            a terminal on the machine
  ai ec2 down             delete it now (all of them, if there are more)

Examples:
  ai ec2 up qwen3.8-27b -- opencode
  ai ec2 up z-image-turbo --hours 2       then, in another terminal, as often as you like:
                                          ai image "a red fox"

It picks the cheapest machine that can run the model, and says what it costs. The machine is
deleted at its deadline, or after 30 minutes without use, even if this computer is off.
"""


class Ec2Error(RuntimeError):
    pass


class NothingRented(Ec2Error):
    """AWS refused to start a machine, so there's nothing to delete."""


class Size(NamedTuple):
    type: str
    gpu_memory: int  # GB
    memory: int  # GB
    cents: int  # an hour


SIZES = [  # cheapest first
    Size("g6.xlarge", 24, 16, 80),
    Size("g6e.xlarge", 48, 32, 186),
    Size("g6e.2xlarge", 48, 64, 224),
]


class Machine(NamedTuple):
    id: str
    type: str
    model: str
    started: str  # when, as AWS writes it

    @property
    def cost(self) -> str:
        """How long it has been running, and roughly what that has cost."""
        hours = (time.time() - datetime.fromisoformat(self.started).timestamp()) / 3600
        return f"{_minutes(hours * 3600)}, about {_dollars(self.type, hours)}"


def main(catalog: dict[str, Any], arguments: list[str]) -> int:
    # Everything after the first -- is the agent's.
    split = arguments.index("--") if "--" in arguments else len(arguments)
    arguments, agent = arguments[:split], arguments[split + 1 :]
    if not arguments or arguments[0] in ("help", "-h", "--help"):
        print(HELP, end="")
        return 0 if arguments else 2

    parser = argparse.ArgumentParser(prog="ai ec2", usage="ai ec2 <command> (see `ai ec2 help`)")
    commands = parser.add_subparsers(dest="command", required=True)
    up = commands.add_parser("up", usage="ai ec2 up <model> [--hours <n>] [-- <agent>...]")
    up.add_argument("model")
    up.add_argument("--hours", type=_hours, default=HOURS)
    commands.add_parser("connect", usage="ai ec2 connect [-- <agent>...]")
    commands.add_parser("extend", usage="ai ec2 extend <hours>").add_argument("hours", type=_hours)
    for name in ("status", "shell", "down"):
        commands.add_parser(name)
    args = parser.parse_args(arguments)
    if agent and args.command not in ("up", "connect"):
        parser.error(f"{args.command} doesn't take an agent")

    _end_cleanly()
    address = catalog["backends"]["ec2"]["base_url"]
    try:
        match args.command:
            case "up":
                return _up(catalog, args.model, args.hours, agent)
            case "connect":
                return _connect(catalog, _need_machine(), agent)
            case "extend":
                for machine in _need_machines():
                    _extend(machine, args.hours)
            case "status":
                _status(address)
            case "shell":
                _need_plugin()
                command = ["aws", "ssm", "start-session", "--target", _need_machine().id]
                os.execvpe("aws", command, _environment())
            case "down":
                _delete_all()
    except (Ec2Error, ValueError) as error:
        print(f"ai ec2: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


def _end_cleanly() -> None:
    """A closed terminal or a `kill` ends this like any error, so everything is still cleaned up."""
    for stop in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(stop, lambda *_: sys.exit(1))


def running() -> list[str]:
    """The model on the rented machine, if there is one and AWS says so."""
    try:
        return [machine.model for machine in _find_machines()]
    except Ec2Error:
        return []


def so_far() -> str:
    """How long the rented machine has run, and its cost, or nothing if there isn't one."""
    with contextlib.suppress(Ec2Error):
        return " and ".join(machine.cost for machine in _find_machines())
    return ""


def _is_running(machine: Machine) -> bool:
    """False only if AWS says so."""
    try:
        return machine.id in (found.id for found in _find_machines())
    except Ec2Error:
        return True


def offer(catalog: dict[str, Any], model: str, command: list[str]) -> int:
    """Connect to the machine if it's running the model, or rent one if the user agrees. Then run
    the command on it."""
    _end_cleanly()
    if machine := _find_machine():
        if machine.model != model:
            raise Ec2Error(f"the rented machine is running {machine.model}: to replace it, ai ec2 down first")
        return _connect(catalog, machine, command)
    size = _size_for(model, catalog["models"][model]["serve"])
    if not ask(
        f"{model} isn't running. Rent a machine for it? It's {_dollars(size.type, 1)} an hour, and ready in"
        f" 10 to 20 minutes.\nIt's deleted after 30 minutes without use, or {HOURS} hours at most."
    ):
        return 1
    return _up(catalog, model, HOURS, command)


def _up(catalog: dict[str, Any], model: str, hours: int, agent: list[str]) -> int:
    _need_plugin()
    container = serving(catalog, model)
    size = _size_for(model, catalog["models"][model]["serve"])
    machine = _launch(model, size, hours, _boot_script(model, container))
    return _connect(catalog, machine, agent)


def _hours(text: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]?", text) or int(text) > MAX_HOURS:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_HOURS}")
    return int(text)


# --- AWS


def _environment() -> dict[str, str]:
    return os.environ | {"AWS_REGION": REGION, "AWS_PAGER": ""}


def _aws(*arguments: str) -> str:
    try:
        result = subprocess.run(
            ["aws", *arguments], env=_environment(), stdin=subprocess.DEVNULL, capture_output=True, text=True
        )
    except FileNotFoundError:
        raise Ec2Error("this needs the AWS CLI: see Start here in the README") from None
    if result.returncode:
        raise Ec2Error(result.stderr.strip() or f"aws {arguments[0]} {arguments[1]} failed")
    return result.stdout.strip()


def _need_plugin() -> None:
    if not shutil.which("session-manager-plugin"):
        raise Ec2Error(
            "the tunnel needs AWS's Session Manager plugin: https://docs.aws.amazon.com/systems-manager"
            "/latest/userguide/session-manager-working-with-install-plugin.html"
        )


def _find_machine() -> Machine | None:
    return next(iter(_find_machines()), None)


def _find_machines() -> list[Machine]:
    """There should be one at most, but two terminals can each rent one at the same moment. It's an
    error if AWS can't be asked."""
    found = _aws(
        *("ec2", "describe-instances", "--output", "text", "--query"),
        "Reservations[].Instances[].[InstanceId, InstanceType, Tags[?Key==`Model`].Value | [0], LaunchTime]",
        *("--filters", f"Name=tag:Name,Values={NAME}"),
        "Name=instance-state-name,Values=pending,running,stopping,stopped",
    )
    return [Machine(*line.split()) for line in found.splitlines()]


def _need_machine() -> Machine:
    return _need_machines()[0]


def _need_machines() -> list[Machine]:
    if machines := _find_machines():
        return machines
    raise Ec2Error("no GPU machine is running")


# --- Its deadline: each machine has a timer of its own


def _timer(machine: Machine) -> str:
    return f"{STOP}-{machine.id}"


def _has_timer(machine: Machine) -> bool:
    query = ("--query", "Schedules[].Name", "--output", "text")
    return bool(_aws("scheduler", "list-schedules", "--name-prefix", _timer(machine), *query))


def _deadline(machine: Machine) -> float | None:
    """When the timer deletes this machine, in seconds since 1970."""
    if not _has_timer(machine):
        return None
    query = ("--query", "ScheduleExpression", "--output", "text")
    timer = _aws("scheduler", "get-schedule", "--name", _timer(machine), *query)
    at = re.match(r"at\((.*?)\)", timer)
    if not at:
        raise Ec2Error(f"can't read the timer {_timer(machine)}: {timer}")
    return datetime.fromisoformat(at[1]).replace(tzinfo=UTC).timestamp()


def _set_deadline(machine: Machine, deadline: float) -> None:
    exists = _has_timer(machine)
    account = _aws("sts", "get-caller-identity", "--query", "Account", "--output", "text")
    target = {
        "Arn": "arn:aws:scheduler:::aws-sdk:ec2:terminateInstances",
        "RoleArn": f"arn:aws:iam::{account}:role/{STOP}",
        "Input": json.dumps({"InstanceIds": [machine.id]}),
    }
    _aws(
        *("scheduler", "update-schedule" if exists else "create-schedule"),
        *("--name", _timer(machine)),
        *("--schedule-expression", f"at({datetime.fromtimestamp(deadline, UTC):%Y-%m-%dT%H:%M:%S})"),
        *("--flexible-time-window", "Mode=OFF", "--action-after-completion", "DELETE"),
        *("--target", json.dumps(target)),
    )
    print(f"It will be deleted at {_clock(deadline)}, or after 30 minutes without use.", flush=True)


def _clock(moment: float) -> str:
    return f"{datetime.fromtimestamp(moment):%a %H:%M}"


def _minutes(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def _extend(machine: Machine, hours: int) -> None:
    now = time.time()
    deadline = (_deadline(machine) or now) + hours * 3600
    if deadline > now + MAX_HOURS * 3600:
        raise Ec2Error(f"that's more than {MAX_HOURS} hours from now")
    print(f"{hours} more h: at most about {_dollars(machine.type, hours)} more.")
    _set_deadline(machine, deadline)


def _status(address: str) -> None:
    if saver := _aws(*FIND_SAVER):
        print(f"{saver} is saving copies of models, for about $0.25 an hour. It deletes itself when done.")
    machines = _find_machines()
    if not machines:
        print("No GPU machine is running.")
    unprotected = []
    for machine in machines:
        if not (deadline := _deadline(machine)):
            unprotected.append(machine.id)
            continue
        until = f"until {_clock(deadline)}, or 30 minutes without use"
        print(f"{machine.id} ({machine.type}) is running {machine.model} {until}.")
        print(f"So far: {machine.cost}, at {_dollars(machine.type, 1)} an hour.")
        if _ready(address, machine.model):
            print(f"Connected: {address}")
        else:
            print("Not connected from here, or still loading: ai ec2 connect")
    if len(machines) > 1:
        print(f"That's {len(machines)} machines, and you're paying for each: ai ec2 down deletes them all.")
    if unprotected:
        raise Ec2Error(f"{' and '.join(unprotected)} is running WITHOUT a deadline: use extend or down")


# --- Starting and deleting it


def _smallest(needs: dict[str, Any]) -> Size | None:
    big_enough = (
        size
        for size in SIZES
        if size.gpu_memory >= needs["gpu_memory"] and size.memory >= needs.get("memory", 0)
    )
    return next(big_enough, None)


def _size_for(model: str, needs: dict[str, Any]) -> Size:
    if size := _smallest(needs):
        return size
    raise Ec2Error(f"{model} needs a bigger machine than any listed in ec2.py")


def _dollars(machine_type: str, hours: float) -> str:
    for size in SIZES:
        if size.type == machine_type:
            return f"${hours * size.cents / 100:.2f}"
    raise Ec2Error(f"no price for {machine_type}")


def fits(needs: dict[str, Any]) -> bool:
    return needs.get("server", "vllm") == "vllm" and _smallest(needs) is not None


def price(needs: dict[str, Any]) -> str:
    size = _smallest(needs)
    return f"{_dollars(size.type, 1)} an hour" if size else ""


def _boot_script(model: str, container: str) -> str:
    account = _aws("sts", "get-caller-identity", "--query", "Account", "--output", "text")
    files = {name: (SERVERS / name).read_text() for name in ("stop-when-idle.sh", "vllm.sh")}
    files["serving.sh"] = container
    lines = ["#!/bin/bash", f"model={model} bucket=self-hosted-ai-models-{account}"]
    for name, content in files.items():
        lines += [f"cat >/opt/{name} <<'END_OF_FILE'", content, "END_OF_FILE"]
    return "\n".join([*lines, (SERVERS / "ec2-boot.sh").read_text()])


def _launch(model: str, size: Size, hours: int, boot_script: str) -> Machine:
    if running := _find_machine():
        raise Ec2Error(
            f"one is already running ({running.id}, with {running.model}): use connect, extend or down"
        )
    print(f"Renting a {size.type} ({size.gpu_memory} GB GPU, {_dollars(size.type, 1)} an hour).", flush=True)
    machine = None
    try:  # until its timer is set, anything that goes wrong (or Ctrl-C) deletes the machine
        machine = _start(model, size, boot_script)
        print(
            f"Started {machine.id} ({size.type}) for {model}: at most about {_dollars(size.type, hours)}",
            end="",
        )
        print(f" for {hours} h.", flush=True)
        _set_deadline(machine, time.time() + hours * 3600)
    except BaseException as error:
        _delete_unprotected(machine, rented=not isinstance(error, NothingRented))
        raise
    return machine


def _start(model: str, size: Size, boot_script: str) -> Machine:
    query = ("--query", "Subnets[].SubnetId", "--output", "text")
    subnets = _aws("ec2", "describe-subnets", "--filters", "Name=default-for-az,Values=true", *query).split()
    tags = {"Name": NAME, "Repo": "amcaughan-personal/self-hosted-ai", "Model": model}
    tagged = ",".join(f"{{Key={key},Value={value}}}" for key, value in tags.items())
    for attempt in range(21):
        if attempt:
            if attempt == 1:
                print("Waiting for AWS to finish deleting the last machine; this can take several minutes.")
                sys.stdout.flush()
            time.sleep(30)
        problem = "no subnets"
        for subnet in subnets:
            try:
                started = _aws(
                    *("ec2", "run-instances", "--launch-template", f"LaunchTemplateName={NAME}"),
                    *("--instance-type", size.type, "--subnet-id", subnet, "--user-data", boot_script),
                    *("--tag-specifications", f"ResourceType=instance,Tags=[{tagged}]"),
                    f"ResourceType=volume,Tags=[{tagged}]",
                    *("--query", "Instances[0].InstanceId", "--output", "text"),
                )
                return Machine(started, size.type, model, datetime.now(UTC).isoformat())
            except Ec2Error as error:
                problem = str(error)
            # Each subnet is a different data centre: if one has no such GPU free, or at all, another may.
            if "InsufficientInstanceCapacity" not in problem and "Unsupported" not in problem:
                break
        if "InsufficientInstanceCapacity" in problem:
            raise NothingRented(f"AWS has no free {size.type} right now; try again later")
        # The last machine uses up the account's GPU allowance until AWS has finished deleting it.
        if "VcpuLimitExceeded" not in problem:
            break
    else:
        raise NothingRented(
            f"{problem}\nIf no machine was being deleted, this account's allowance is too small: ask AWS for"
            ' more, under Service Quotas > EC2 > "Running On-Demand G and VT instances"'
        )
    raise Ec2Error(problem)


def _delete_unprotected(machine: Machine | None, rented: bool) -> None:
    for stop in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(stop, signal.SIG_IGN)  # nothing may interrupt this, here or in `aws`
    try:
        # Unless AWS said no, it may have started one, and can take a moment to list it.
        for attempt in range(4 if rented else 0):
            if attempt:
                time.sleep(5)
            # Not one that another terminal rented: that has its deadline.
            found = [machine] if machine else [m for m in _find_machines() if not _has_timer(m)]
            if found:
                print("ai ec2: that didn't finish, so deleting the machine", file=sys.stderr)
                _aws("ec2", "terminate-instances", "--instance-ids", *(m.id for m in found))
                return
    except Ec2Error as error:
        which = machine.id if machine else "any machine that was started"
        print(f"ai ec2: COULDN'T DELETE {which}: check the AWS console. {error}", file=sys.stderr)


def _delete_all() -> None:
    problems = []
    for machine in _need_machines():
        try:
            _delete(machine)
        except Ec2Error as error:
            problems.append(f"COULDN'T DELETE {machine.id}: {error}")
    if problems:
        raise Ec2Error("\n".join(problems))


def _delete(machine: Machine) -> None:
    _aws("ec2", "terminate-instances", "--instance-ids", machine.id)
    print(f"Deleted {machine.id}. It ran {machine.model} for {machine.cost}.")
    # Its timer would only try to delete a machine that's gone, but there's no reason to keep it.
    with contextlib.suppress(Ec2Error):
        _aws("scheduler", "delete-schedule", "--name", _timer(machine))


# --- Connecting to it


class Tunnel:
    """Makes the machine's port 8000 a port here, reopening it as needed: sessions close after a
    while without traffic, and can't open until the machine has started."""

    def __init__(self, machine: Machine, port: int) -> None:
        self.machine = machine
        self.port = port
        self.ended = ""  # why it stopped for good
        self._closing = threading.Event()
        self._session: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._keep_open, daemon=True)
        self._thread.start()

    def close(self) -> None:
        with self._lock:  # so that no session starts after this
            self._closing.set()
            self._stop_session()
        self._thread.join(timeout=3)

    def _keep_open(self) -> None:
        while not self._closing.is_set():
            self._open_once()
            if self._closing.wait(0):
                return
            try:
                deleted = self._is_deleted()
            except Ec2Error as error:
                self.ended = f"lost touch with AWS: {error}"
                return
            if deleted:
                self.ended = "the machine has been deleted"
                return

    def _is_deleted(self) -> bool:
        """AWS's list can miss a running machine for a moment, so it takes a few looks to be sure."""
        for _ in range(4):
            time.sleep(5)
            if self.machine.id in (machine.id for machine in _find_machines()):
                return False
        return True

    def _open_once(self) -> None:
        ports = f"portNumber=8000,localPortNumber={self.port}"
        command = ["aws", "ssm", "start-session", "--target", self.machine.id]
        command += ["--document-name", "AWS-StartPortForwardingSession", "--parameters", ports]
        with tempfile.TemporaryFile() as log:
            with self._lock:
                if self._closing.is_set():
                    return
                # Its own process group, so that stopping it also stops the plugin, which does the work.
                self._session = session = subprocess.Popen(
                    command,
                    env=_environment(),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            # One opened too early can hang without an error, so each gets 20 seconds to open.
            opened = False
            for _ in range(20):
                time.sleep(1)
                opened = b"Waiting for connections" in os.pread(log.fileno(), 100_000, 0)
                if opened or session.poll() is not None:
                    break
            if not opened:
                self._stop_session()
            session.wait()

    def _stop_session(self) -> None:
        if self._session and self._session.poll() is None:
            os.killpg(self._session.pid, signal.SIGTERM)


def _connect(catalog: dict[str, Any], machine: Machine, agent: list[str]) -> int:
    _need_plugin()
    if not _has_timer(machine):  # this computer stopped between renting it and setting one
        print(f"{machine.id} has no deadline, so it gets one: {HOURS} hours from now.")
        _set_deadline(machine, time.time() + HOURS * 3600)
    address = catalog["backends"]["ec2"]["base_url"]
    print(f"Connecting to {machine.model}. A new machine takes 10 to 20 minutes to load it.", flush=True)
    began = time.time()
    tunnel = Tunnel(machine, urlsplit(address).port or 80)
    try:
        _wait_until_ready(tunnel, address)
        if agent:
            # Ctrl-C is for the agent. (A handler, unlike SIG_IGN, isn't passed on to it.)
            signal.signal(signal.SIGINT, lambda *_: None)
            return run_agent(agent, machine.model, "ec2")
        print(f"Ready after {_minutes(time.time() - began)}. Leave this open, and in another terminal:")
        print(f"  {example(catalog, machine.model, 'ec2')}")
        print("Or point any tool that speaks the OpenAI API at it (any API key will do):")
        print(f"  address {address}, model {machine.model}")
        print(f"That's a private tunnel from this computer to {machine.id}: nothing else can reach it.")
        print("Ctrl-C disconnects, but leaves the machine running.", flush=True)
        while not tunnel.ended:
            time.sleep(1)
        raise Ec2Error(tunnel.ended)
    finally:
        tunnel.close()
        if tunnel.ended != "the machine has been deleted" and (not agent or _is_running(machine)):
            rate = f"at {_dollars(machine.type, 1)} an hour"
            print(
                f"Disconnected. {machine.id} is still running, {rate}: `ai ec2 down` deletes it.", flush=True
            )


def _wait_until_ready(tunnel: Tunnel, address: str) -> None:
    shown, unreachable, checks = "", 0, 0
    while not _ready(address, tunnel.machine.model):
        if tunnel.ended:
            raise Ec2Error(tunnel.ended)
        if checks % 6 == 0:  # every 30 seconds
            stage = _stage(tunnel.machine)
            if stage and stage != shown:
                print(f"{datetime.now():%H:%M} {stage}", flush=True)
                shown = stage
            # Not on the first look: it may have been fixed since, and the tunnel is only just opening.
            if stage.startswith("FAILED") and checks:
                raise Ec2Error("the model didn't start. To look: ai ec2 shell. To delete it: ai ec2 down")
            unreachable += stage == "model ready"
            if unreachable == 5:
                raise Ec2Error(
                    "the model is ready, but the tunnel isn't getting through. Try: ai ec2 connect"
                )
        checks += 1
        time.sleep(5)


def _ready(address: str, model: str) -> bool:
    return model in served(address)


def _stage(machine: Machine) -> str:
    """What the machine last said it's doing: ec2-boot.sh's "stage:" lines, from AWS's copy of its
    console, which works without the tunnel."""
    query = ("--query", "Output", "--output", "text")
    try:
        console = _aws("ec2", "get-console-output", "--latest", "--instance-id", machine.id, *query)
    except Ec2Error:
        return ""
    stages = re.findall(r"stage: ([^\r\n]*)", console)
    return stages[-1].strip() if stages else ""
