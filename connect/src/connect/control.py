"""`ai start`, `ai status`, `ai stop` and `ai exec`: which model is up, wherever that is."""

import argparse
import os
import re
import select
import signal
import subprocess
import sys
import termios
import tty
import urllib.request
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from connect.catalog import full_name, makes, short_name
from connect.menu import which_model
from connect.place import Up, ask, example
from connect.progress import DOT, working
from connect.where import PLACES, about, places, price, resolve

# As in /proc/net/tcp: 127.0.0.1, ::1, and the first as the second would write it
THIS_COMPUTER = ("0100007F", "0" * 24 + "01000000", "0" * 16 + "FFFF0000" + "0100007F")
OPEN = "01"
SECONDS = 10  # to object before something that's being made is lost
BUSY = re.compile(r"^[a-z_]+:num_requests_(?:running|waiting)\S* [1-9]", re.MULTILINE)  # as stop-when-idle.sh


def up(catalog: dict[str, Any], certain: bool = False) -> Iterator[tuple[str, Up]]:
    """Each place where a model is running or starting."""
    for name, place in PLACES.items():
        if name in catalog["backends"] and (found := place.now(catalog, certain)):
            yield name, found


def describe(catalog: dict[str, Any], found: Up) -> str:
    cost = f": {found.cost}" if found.cost else ""
    return f"{short_name(catalog, found.model)} is {'up' if found.ready else 'starting'}{cost}"


def remind(catalog: dict[str, Any]) -> None:
    """After each command, so that nobody forgets that they're paying. It takes no time, and says nothing
    if nothing that costs money is up."""
    for name, place in PLACES.items():
        if name in catalog["backends"] and place.so_far() and (found := place.now(catalog)):
            print(f"{describe(catalog, found)}. Stop it: ai stop", file=sys.stderr)


def status(catalog: dict[str, Any]) -> int:
    try:
        found = list(up(catalog, certain=True))
    except RuntimeError as error:
        print(f"ai status: {error}", file=sys.stderr)
        return 1
    for place, model in found:
        print(f"{describe(catalog, model)}, {about(place)[0]}")
        print(f"  address {catalog['backends'][place]['base_url']}, model {model.model}")
    if not found:
        print("Nothing is running.")
    return 0


def start(catalog: dict[str, Any], arguments: list[str]) -> int:
    parser = _parser("start", "[<model>] [--on <place>] [--hours <n>] [--rent <dollars>]")
    parser.add_argument("model", nargs="?")
    args = parser.parse_args(arguments)
    try:
        if not (chosen := _which(catalog, args.model, args.on)):
            return 1
        model, place = chosen
        if not bring_up(catalog, model, place, args.hours, args.rent):
            return 1
    except (ValueError, RuntimeError) as error:
        print(f"ai start: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    print(f"To use it: ai, or {example(catalog, model, place)}")
    print("Or point any tool that speaks the OpenAI API at it (any API key will do):")
    print(f"  address {catalog['backends'][place]['base_url']}, model {model}")
    return 0


def execute(catalog: dict[str, Any], arguments: list[str]) -> int:
    """Run one command with a model up, and stop the model afterwards, unless it was up already."""
    split = arguments.index("--") if "--" in arguments else len(arguments)
    parser = _parser("exec", "<model> [--on <place>] [--hours <n>] [--rent <dollars>] -- <command>")
    parser.add_argument("model")
    args, command = parser.parse_args(arguments[:split]), arguments[split + 1 :]
    if not command:
        parser.error("which command? Put it after --")
    place, ours = "", False
    try:
        model, place = _which(catalog, args.model, args.on) or ("", "")
        ours = not any(name == place for name, _ in up(catalog, certain=True))
        if not bring_up(catalog, model, place, args.hours, args.rent):
            ours = False  # nothing was started
            return 1
        return subprocess.run(command).returncode
    except (ValueError, RuntimeError, OSError) as error:
        print(f"ai exec: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        if ours and any(name == place for name, _ in up(catalog)):
            for each in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                signal.signal(each, signal.SIG_IGN)  # nothing may interrupt this
            if _stop(catalog, place):
                sys.exit(1)


def bring_up(
    catalog: dict[str, Any],
    model: str,
    place: str,
    hours: float | None = None,
    most: float | None = None,
) -> bool:
    """False if the user said no. Only a person can agree to pay, now or beforehand with --rent."""
    name, cost = short_name(catalog, model), price(catalog, model, place)
    found = PLACES[place].now(catalog, certain=True)
    is_a_person = sys.stdin.isatty() and sys.stderr.isatty()
    if found and found.model != model:
        other = short_name(catalog, found.model)
        if not is_a_person:
            raise ValueError(f"{other} is up there, and only one can be: ai stop")
        print(f"{describe(catalog, found)}. Only one can be up at a time.", file=sys.stderr)
        new = f"its machine is deleted, and another is rented for {cost}, ready in 5 to 20 minutes"
        if not ask(f"Replace it with {name}?" + (f" Then {new}." if cost else "")) or stop(catalog, place):
            return False
    elif not found and cost and most is None:
        if not is_a_person:
            raise ValueError(f"{name} costs {cost}: to agree to that beforehand, add --rent <most dollars>")
        limit = "1 hour" if hours == 1 else f"{hours or 4:g} hours"
        if not ask(
            f"Rent a machine for {name}? It's {cost}, and ready in 5 to 20 minutes.\n"
            f"It's deleted after 30 minutes without use, or {limit} at most."
        ):
            return False
    PLACES[place].begin(catalog, model, hours, most)
    return True


def stop(catalog: dict[str, Any], only: str | None = None) -> int:
    """Stop everything that's up, or what's in one place. If something is being made, a person has a
    moment to object, but silence is a yes: they did ask for this."""
    try:
        found = [(place, each) for place, each in up(catalog, certain=True) if only in (None, place)]
    except RuntimeError as error:
        print(f"ai stop: COULDN'T CHECK what's running, so it may still be: {error}", file=sys.stderr)
        return 1
    if not found:
        print("Nothing is running.")
    failed = 0
    for place, each in found:
        name = short_name(catalog, each.model)
        if each.ready and _is_busy(catalog["backends"][place]["base_url"]):
            print(f"{name} is in the middle of something, which would be lost.", file=sys.stderr)
            if sys.stdin.isatty() and not _go_ahead(f"Stopping {name}"):
                print(f"Kept. {describe(catalog, each)}", file=sys.stderr)
                failed = 1
                continue
        failed = _stop(catalog, place) or failed
    return failed


def _stop(catalog: dict[str, Any], place: str) -> int:
    try:
        with working("Stopping it"):
            PLACES[place].end(catalog)
    except RuntimeError as error:
        print(
            f"ai stop: {error}\nIT'S STILL RUNNING. Sign in again if that's the problem, then: ai stop\n"
            "Otherwise it's deleted after 30 minutes without use, or at its deadline.",
            file=sys.stderr,
        )
        return 1
    return 0


def _which(catalog: dict[str, Any], model: str | None, place: str | None) -> tuple[str, str] | None:
    """The model asked for, and where. A person who doesn't say is asked."""
    if place and place not in PLACES:
        raise ValueError(f"nothing can be started on {place!r} (it can on: {', '.join(PLACES)})")
    can = {
        name: found
        for name in catalog["models"]
        if (found := [p for p in places(catalog, name) if p in PLACES and place in (None, p)])
    }
    if not model:
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            raise ValueError(f"which model? One of: {', '.join(short_name(catalog, name) for name in can)}")
        kinds = {"images": "pictures", "transcripts": "writes down speech"}
        said = {}
        for name in can:
            kind = makes(catalog, name)
            said[name] = f"{kinds.get(kind, kind)}: {catalog['models'][name].get('about', '')}"
        active = [(each.model, name) for name, each in up(catalog)]
        return which_model(catalog, said, active, only=[place] if place else list(PLACES))
    model = full_name(catalog, model)
    if model not in catalog["models"]:
        raise ValueError(f"no model {model!r} (have: {', '.join(short_name(catalog, name) for name in can)})")
    if model not in can:
        found = resolve(catalog, model, place)  # says why, if it can't be there at all
        raise ValueError(f"{model} is always ready on {found.backend}, so it needs no starting")
    return model, can[model][0]


def _is_busy(address: str) -> bool:
    """Is it making something, by its own count, or sending the result? Its count doesn't include that,
    which can take longer than making a picture. So also: is anything here connected to it?"""
    port = f"{urlsplit(address).port:04X}"
    for file in ("/proc/net/tcp", "/proc/net/tcp6"):
        with suppress(OSError):
            for line in Path(file).read_text().splitlines()[1:]:
                _, _, remote, state = line.split()[:4]
                if state == OPEN and remote in [f"{here}:{port}" for here in THIS_COMPUTER]:
                    return True
    try:
        with urllib.request.urlopen(f"{address.removesuffix('/v1')}/metrics", timeout=5) as response:
            return bool(BUSY.search(response.read().decode()))
    except OSError, ValueError:
        return False


def _go_ahead(what: str) -> bool:
    """Enter, or no answer. n, Esc or Ctrl-C keeps it."""
    terminal = sys.stdin.fileno()
    before = termios.tcgetattr(terminal)
    try:
        tty.setcbreak(terminal)
        for left in range(SECONDS, 0, -1):
            line = f"{DOT} {what} in {left} s.  Enter: now   n: keep it "
            print(f"\r\x1b[K{line}", end="", file=sys.stderr, flush=True)
            if select.select([terminal], [], [], 1)[0]:
                return os.read(terminal, 8)[:1] in (b"\n", b"\r", b"y", b"Y")
        return True
    except KeyboardInterrupt:
        return False
    finally:
        termios.tcsetattr(terminal, termios.TCSADRAIN, before)
        print(file=sys.stderr)


def _parser(name: str, usage: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"ai {name}", usage=f"ai {name} {usage}")
    parser.add_argument("--on", help="where: " + ", ".join(PLACES))
    parser.add_argument("--hours", type=_hours, help="at most this long, if it's rented (default: 4)")
    parser.add_argument("--rent", type=_dollars, help="agree to pay for a machine, at most this many dollars")
    return parser


def _hours(text: str) -> float:
    return _number(text, 0.5, 12)


def _dollars(text: str) -> float:
    return _number(text, 0.01, 100)


def _number(text: str, least: float, most: float) -> float:
    with suppress(ValueError):
        if least <= float(text) <= most:
            return float(text)
    raise argparse.ArgumentTypeError(f"must be from {least} to {most}")
