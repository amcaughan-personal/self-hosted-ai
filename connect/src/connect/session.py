"""What the menu opens for pictures, speech, music and video: ask, see the result, ask again."""

import os
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from connect.actions import ACTIONS, can
from connect.catalog import makes
from connect.menu import KINDS, begin_with, which_model
from connect.picker import pick
from connect.where import PLACES, price, so_far

Make = Callable[[list[str]], list[Path]]  # `ai image`, `ai speech` and so on, given its arguments
FLAGS = ("size", "seconds", "voice")  # choices with an option of their own; others go through --set


@dataclass
class Session:
    catalog: dict[str, Any]
    kind: str
    model: str
    place: str
    output: Path
    make: Make
    how: str  # which action
    start: Path | None  # what it begins with
    prompt: str = ""
    chosen: dict[str, str] = field(default_factory=dict)
    before: list[Path | None] = field(default_factory=list)  # what `start` was, for /undo
    last: Path | None = None  # what was made last

    def __post_init__(self) -> None:
        able = can(self.catalog, self.model)
        self.actions = {a.name: a for a in ACTIONS if a.kind == self.kind and a.name in able}
        self.choices = self.catalog["models"][self.model].get("choices", {})

    def run(self) -> None:
        """Until the user leaves. Starts with `prompt`, if there is one."""
        print(self._about(), file=sys.stderr)
        if self.prompt:
            self._make()
        self._help()
        while True:
            try:
                said = input("\n> ").strip()
            except EOFError, KeyboardInterrupt:
                print(file=sys.stderr)
                break
            if said in ("/quit", "/q"):
                break
            if said:
                with suppress(KeyboardInterrupt):
                    self._do(said)
        self._leave()

    def _do(self, said: str) -> None:
        name, _, rest = said[1:].partition(" ")
        rest = rest.strip()
        if not said.startswith("/"):
            self.prompt = said
            self._make()
        elif name == "again" and self.prompt:
            if self.before and self.start:  # from what the last one began with, not from the last one
                self.start = self.before.pop()
            self._make()
        elif name == "undo" and self.before:
            self.start = self.before.pop()
            print(f"Back to {self.start.name if self.start else 'the beginning'}", file=sys.stderr)
        elif name == "from" and self.actions[self.how].needs:
            self._begin(self.how)
        elif name in self.actions:
            if self._begin(name) and rest:
                self.prompt = rest
                self._make()
        elif name == "model":
            self._switch()
        elif name in self.choices:
            options = [str(option) for option in self.choices[name]]
            row = None if rest else pick(f"{name}:", options)
            if rest or row is not None:
                self.chosen[name] = rest or options[row or 0]
                print(f"{name}: {self.chosen[name]}", file=sys.stderr)
        else:
            self._help()

    def _begin(self, how: str) -> bool:
        """Switch to an action. Changing a picture begins with the last one made, without asking."""
        needs, start = self.actions[how].needs, None
        if needs:
            last = self.last if how != self.how and self.kind == "images" else None
            start = last or begin_with(self.output, needs)
            if not start:
                return False
        self.how, self.start, self.before = how, start, []
        print(f"{self.actions[how].label}{f': {start.name}' if start else ''}", file=sys.stderr)
        return True

    def _make(self) -> None:
        arguments = [self.prompt]
        if self.start:
            arguments += [self.actions[self.how].flag, str(self.start)]
            arguments += ["--how", self.how]
        for name, value in self.chosen.items():
            arguments += [f"--{name}", value] if name in FLAGS else ["--set", f"{name}={value}"]
        try:
            made = self.make(arguments)
        except (ValueError, RuntimeError, OSError) as error:
            print(f"ai: {error}", file=sys.stderr)
            return
        if made:
            self.last = made[-1]
            if self.start and self.kind == "images":  # so that the next request adds to this one
                self.before.append(self.start)
                self.start = self.last

    def _help(self) -> None:
        action = self.actions[self.how]
        names = ["again", *(["undo"] if action.needs == "picture" and self.kind == "images" else [])]
        names += ["from"] if action.needs else []
        names += [name for name in self.actions if name != self.how]
        names += [*self.choices, "model", "quit"]
        print(f"\n{action.question}  Or: {'  '.join('/' + name for name in names)}", file=sys.stderr)

    def _switch(self) -> None:
        """Carry on with another model, beginning with the last request. This becomes that session."""
        models = {
            name: can(self.catalog, name)[self.how]
            for name in self.catalog["models"]
            if makes(self.catalog, name) == self.kind and self.how in can(self.catalog, name)
        }
        models.pop(self.model)
        if not models:
            print("No other model can do this.", file=sys.stderr)
            return
        if not (found := which_model(models, self.catalog, None, [])):
            return
        model, place = found
        start = self.before[-1] if self.before else self.start
        command = ["session", next(k[2] for k in KINDS if k[0] == self.kind), self.prompt]
        command += ["--from", str(start), "--how", self.how] if start else []
        cost = price(self.catalog, model, place)
        if self.place == place and cost:  # a rented place runs one model at a time
            title = f"{model} needs its own machine ({cost}), ready in 5 to 20 minutes"
            if pick(title, ["Delete this machine and rent that one", f"Stay with {self.model}"]) != 0:
                return
            if PLACES[place].main(self.catalog, ["down"]) == 0:
                _become([place, "up", model, "--", *command])
            return
        self._leave()
        _become([*command, "--model", model, "--on", place])

    def _about(self) -> str:
        cost = so_far(self.place)
        return f"{self.model} on {self.place}{f', {cost} so far' if cost else ''}"

    def _leave(self) -> None:
        """Nobody should forget that they're paying for a machine."""
        if not (cost := so_far(self.place)):
            return
        options = ["Leave it running: it's deleted after 30 minutes without use", "Delete it now"]
        with suppress(KeyboardInterrupt):
            if pick(f"The rented machine: {cost} so far", options) == 1:
                PLACES[self.place].main(self.catalog, ["down"])


def _become(command: list[str]) -> None:
    os.execv(sys.executable, [sys.executable, "-m", "connect", *command])
