"""What the menu opens for pictures, speech, music and video: ask, see the result, ask again."""

import sys
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from connect import lora
from connect.actions import ACTIONS, Action, can
from connect.catalog import short_name
from connect.control import stop
from connect.menu import begin_with, typed
from connect.options import describe, options
from connect.picker import pick
from connect.where import PLACES, about, so_far

Make = Callable[[list[str]], list[Path]]  # `ai image`, `ai speech` and so on, given its arguments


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

    @property
    def options(self) -> dict[str, dict[str, Any]]:
        """What it can be told, for what it's doing now."""
        found = options(self.catalog["models"][self.model], self.how)
        if loras := lora.names(self.catalog, self.model):
            found["lora"] = {"about": "Use a LoRA", "values": [lora.NONE, *loras]}
        return found

    def run(self) -> None:
        """Until the user leaves. Starts with `prompt`, if there is one."""
        print(f"{short_name(self.catalog, self.model)}, {about(self.place)[0]}", file=sys.stderr)
        for tip in self.catalog["models"][self.model].get("prompt", {}).get("tips", []):
            print(f"  {tip}", file=sys.stderr)
        if self.prompt:
            self._make()
        while True:
            try:
                said = typed(f"{self.actions[self.how].question}  (/options for more)")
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
        elif name == "stop":
            if stop(self.catalog, self.place) == 0:
                raise EOFError
        elif name == "set":
            self._set(rest or typed("Which setting? Such as num_inference_steps=20"))
        elif name in self.options:
            if value := rest or self._choose(name):
                self.chosen[name] = value
                print(f"{name}: {value}", file=sys.stderr)
        else:
            self._more()

    def _choose(self, name: str) -> str:
        """One of the values that it suggests, or another. Nothing to leave it as it is."""
        option = self.options[name]
        values = [str(value) for value in option.get("values", [])]
        if values:
            other = [] if name == "lora" else ["Something else: type it"]
            row = pick(f"{name}:", [*values, *other])
            if row is None or row < len(values):
                return "" if row is None else values[row]
        return typed(f"{name}: {describe(option, self.chosen.get(name))}")

    def _more(self) -> None:
        """Everything else that this model can do now, as a list. Each can also be typed."""
        rows = [("/again", "Make the last one again, a little different")] if self.prompt else []
        rows += [("/undo", "Go back one")] if self.before else []
        rows += [("/from", "Start from something else")] if self.actions[self.how].needs else []
        rows += [(f"/{name}", action.label) for name, action in self.actions.items() if name != self.how]
        for name, option in self.options.items():
            rows.append((f"/{name}", describe(option, self.chosen.get(name))))
        rows += [("/set", "Any other setting of the model, as <name>=<value>")]
        rows += [("/quit", "Leave, and choose whether to stop the model")]
        row = pick("What would you like to do?", rows)
        if row is not None:
            self._do(rows[row][0])

    def _set(self, said: str) -> None:
        name, equals, value = (part.strip() for part in said.partition("="))
        if name and equals:
            self.chosen[name] = value
            print(f"{name}: {value}", file=sys.stderr)
        elif name:
            print("Write it as <name>=<value>", file=sys.stderr)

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
        everything = self.catalog["models"][self.model].get("options", {})
        for name, value in self.chosen.items():
            if name in self.options and value != lora.NONE:
                arguments.append(f"--{name}={value}")
            elif name not in self.options and name not in everything:  # or it's for something else
                arguments += ["--set", f"{name}={value}"]
        try:
            made = self.make(arguments)
        except (ValueError, RuntimeError, OSError) as error:
            print(f"ai: {error}", file=sys.stderr)
            return
        if made:
            self.last = made[-1]
            if cost := so_far(self.place):
                print(f"  the machine: {cost}", file=sys.stderr)
            if self.start and self.kind == "images":  # so that the next request adds to this one
                self.before.append(self.start)
                self.start = self.last

    def _leave(self) -> None:
        """Nobody should forget that they're paying for a machine."""
        if not so_far(self.place) or not (up := PLACES[self.place].now(self.catalog)):
            return
        options = ["Keep it up: it's deleted after 30 minutes without use", "Stop it now"]
        with suppress(KeyboardInterrupt):
            if pick(f"You're leaving {short_name(self.catalog, up.model)}:", options) == 1:
                stop(self.catalog, self.place)
