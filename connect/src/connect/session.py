"""What the menu opens for pictures, speech, music and video: ask, see the result, ask again."""

import os
import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from connect.actions import ACTIONS, Action, can
from connect.catalog import makes
from connect.menu import KINDS, begin_with, typed, which_model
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
        models = [name for name in self.catalog["models"] if makes(self.catalog, name) == self.kind]
        self.able = {name: can(self.catalog, name) for name in models}
        actions = {action.name: action for action in ACTIONS if action.kind == self.kind}
        self.actions = {n: action for n, action in actions.items() if n in self.able[self.model]}
        others = {name for does in self.able.values() for name in does} - self.actions.keys()
        self.elsewhere = {n: action for n, action in actions.items() if n in others}  # needs another model
        self.choices = self.catalog["models"][self.model].get("choices", {})

    def run(self) -> None:
        """Until the user leaves. Starts with `prompt`, if there is one."""
        print(f"{self.model} on {self.place}", file=sys.stderr)
        if self.prompt:
            self._make()
        while True:
            try:
                said = typed(f"{self.actions[self.how].question}  (/ to do something else)")
                with suppress(KeyboardInterrupt):
                    self._do(said)
            except EOFError, KeyboardInterrupt:
                print(file=sys.stderr)
                break
        self._leave()

    def _do(self, said: str) -> None:
        name, _, rest = said[1:].partition(" ")
        rest = rest.strip()
        if not said:
            return
        if not said.startswith("/"):
            self.prompt = said
            self._make()
        elif name in ("quit", "q"):
            raise EOFError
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
        elif name in self.elsewhere:
            self._switch(self.elsewhere[name], rest)
        elif name == "model":
            self._switch(self.actions[self.how])
        elif name in self.choices:
            options = [str(option) for option in self.choices[name]]
            row = None if rest else pick(f"{name}:", options)
            if rest or row is not None:
                self.chosen[name] = rest or options[row or 0]
                print(f"{name}: {self.chosen[name]}", file=sys.stderr)
        else:
            self._more()

    def _more(self) -> None:
        """Everything else that can be done now, as a list. Each can also be typed."""
        rows = [("/again", "Make the last one again, a little different")] if self.prompt else []
        rows += [("/undo", "Go back one")] if self.before else []
        rows += [("/from", "Start from something else")] if self.actions[self.how].needs else []
        rows += [(f"/{name}", action.label) for name, action in self.actions.items() if name != self.how]
        rows += [
            (f"/{name}", f"{action.label}, with another model") for name, action in self.elsewhere.items()
        ]
        rows += [(f"/{name}", f"Choose the {name}{self._now(name)}") for name in self.choices]
        others = [name for name, does in self.able.items() if self.how in does and name != self.model]
        rows += [("/model", "The last request again, with another model")] if others else []
        rows += [("/quit", "Leave")]
        row = pick("What would you like to do?", rows)
        if row is not None:
            self._do(rows[row][0])

    def _now(self, choice: str) -> str:
        usual = self.catalog["models"][self.model].get("settings", {}).get(choice)
        value = self.chosen.get(choice, usual)
        return f", now {value}" if value else ""

    def _begin(self, how: str) -> bool:
        """Switch to an action. Changing a picture begins with the last one made, without asking."""
        needs = self.actions[how].needs
        start = self._start_for(self.actions[how]) if needs else None
        if needs and not start:
            return False
        self.how, self.start, self.before = how, start, []
        print(f"{self.actions[how].label}{f': {start.name}' if start else ''}", file=sys.stderr)
        return True

    def _start_for(self, action: Action) -> Path | None:
        last = self.last if action.name != self.how and self.kind == "images" else None
        return last or begin_with(self.output, action.needs)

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
            if cost := so_far(self.place):
                print(f"  the machine so far: {cost}", file=sys.stderr)
            if self.start and self.kind == "images":  # so that the next request adds to this one
                self.before.append(self.start)
                self.start = self.last

    def _switch(self, action: Action, prompt: str = "") -> None:
        """Carry on with another model, to do this with it. This becomes that session."""
        models = {n: does[action.name] for n, does in self.able.items() if action.name in does}
        models.pop(self.model, None)
        if not models:
            print("No other model can do this.", file=sys.stderr)
            return
        if action.name == self.how:  # the last request again, from what that began with
            prompt, start = self.prompt, self.before[-1] if self.before else self.start
        else:
            start = self._start_for(action) if action.needs else None
            if action.needs and not start:
                return
        if not (found := which_model(self.catalog, models)):
            return
        if not (prompt := prompt or typed(action.question)):
            return
        model, place = found
        command = ["session", next(k[2] for k in KINDS if k[0] == self.kind), prompt]
        command += ["--from", str(start), "--how", action.name] if start else []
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
