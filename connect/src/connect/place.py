"""A place that can start a model: what each one has to do, and what they share."""

import sys
from typing import Any, NamedTuple, Protocol

from connect.catalog import makes, short_name
from connect.progress import DOT


class Up(NamedTuple):
    """A model that's running, or starting."""

    model: str
    ready: bool
    cost: str  # such as "$0.42 so far ($1.86 an hour)", or nothing if it's free


class Place(Protocol):
    """A module or an object with these functions. where.py lists them, and nothing else asks which is
    which."""

    def begin(
        self, catalog: dict[str, Any], model: str, hours: float | None = None, most: float | None = None
    ) -> None:
        """Start the model, or connect to it, without asking, and wait until it answers. It stays when
        this ends. If it costs money: for at most this many hours, and dollars, and
        then it must stop by itself, even if this computer is off."""

    def end(self, catalog: dict[str, Any]) -> None:
        """Stop what it's running, and say what it cost. An error if that isn't sure."""

    def now(self, catalog: dict[str, Any], certain: bool = False) -> Up | None:
        """What's running. If that can't be found out, it's what was last known, or if it has to be
        `certain`, an error."""

    def fits(self, needs: dict[str, Any]) -> bool:
        """Can it run a model that needs this (its `serve`)?"""

    def price(self, needs: dict[str, Any]) -> str:
        """What that costs, such as "$1.86 an hour", or nothing if it's free."""

    def about(self) -> tuple[str, str]:
        """For the menu: what to call this place, and how soon a model is ready there, in a few words."""

    def so_far(self) -> str:
        """What it has cost, as in `Up`. It's asked after everything that's made, so it can't be slow."""

    def main(self, catalog: dict[str, Any], arguments: list[str]) -> int:
        """`ai <place> ...`: whatever only makes sense there. The rest is in control.py."""


def ask(question: str) -> bool:
    print(f"{DOT} {question} [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def example(catalog: dict[str, Any], model: str, backend: str) -> str:
    commands = {
        "images": 'ai image "a red fox"',
        "speech": 'ai speech "Hello there."',
        "music": 'ai music "slow jazz piano"',
        "video": 'ai video "a red fox running"',
        "transcripts": "ai transcribe recording.mp3",
    }
    command = commands.get(makes(catalog, model), "ai opencode")
    return f"{command} --model {short_name(catalog, model)} --on {backend}"
