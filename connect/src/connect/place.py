"""A place that can start a model: what each one has to do, and what they share."""

import subprocess
import sys
from typing import Any, Protocol

from connect.catalog import makes, short_name
from connect.progress import DOT


class Place(Protocol):
    """A module or an object with these functions. where.py lists them, and nothing else asks which is
    which."""

    def main(self, catalog: dict[str, Any], arguments: list[str]) -> int:
        """`ai <place> ...`. All have `up <model> [-- <command>]`, `status` and `down`. If it costs
        money, whatever `up` starts must also stop by itself, even if this computer is off."""

    def offer(self, catalog: dict[str, Any], model: str, command: list[str]) -> int:
        """Start the model if the user agrees, then run the `ai` command on it. Without a command, say
        how other programs can use it."""

    def fits(self, needs: dict[str, Any]) -> bool:
        """Can it run a model that needs this (its `serve`)?"""

    def price(self, needs: dict[str, Any]) -> str:
        """What that costs, such as "$1.86 an hour", or nothing if it's free."""

    def about(self) -> tuple[str, str]:
        """For the menu: what to call this place, and how soon a model is ready there, in a few words."""

    def running(self) -> list[str]:
        """The models it's running that may not be connected. Those that are answer at its address."""

    def so_far(self) -> str:
        """How long what it's paying for has run, and the cost, or nothing if there isn't any."""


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


def run_agent(command: list[str], model: str, backend: str) -> int:
    return subprocess.run(
        [sys.executable, "-m", "connect", *command, "--model", model, "--on", backend]
    ).returncode
