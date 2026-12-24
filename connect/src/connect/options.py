"""What a model can be told besides the prompt: `[options]` in its model.toml. The menu, `ai help` and the
commands' own options all come from that, so a new one needs no code. Each has:

    about     what it does, in a few words
    usual     what's sent if the user doesn't say, if anything
    values    some to choose from. Others work too
    for       the only thing that it's for, from the model's `does`, if it isn't for all of them"""

import json
from contextlib import suppress
from typing import Any

FIELDS = {"about", "usual", "values", "for"}
TAKEN = {"count", "file", "from", "how", "like", "lora", "lyrics", "model", "on", "out", "plan", "prompt"}
TAKEN |= {"seed", "set"}  # they mean something else to every command


def check(entry: dict[str, Any]) -> None:
    for name, option in entry.get("options", {}).items():
        if name in TAKEN:
            raise ValueError(f"an option can't be called {name}")
        if unknown := option.keys() - FIELDS:
            raise ValueError(f"the option {name} has {', '.join(sorted(unknown))}")


def options(entry: dict[str, Any], how: str | None = None) -> dict[str, dict[str, Any]]:
    """Those of a model that are for everything it does, and for `how`."""
    found = entry.get("options", {})
    return {name: option for name, option in found.items() if option.get("for") in (None, how)}


def usual(entry: dict[str, Any], how: str | None = None) -> dict[str, Any]:
    """What's sent if the user doesn't say anything."""
    return {name: option["usual"] for name, option in options(entry, how).items() if "usual" in option}


def read(entry: dict[str, Any], changes: list[str]) -> dict[str, Any]:
    """What <name>=<value> asks for, each. Values are read as JSON if they can be, so 4 is a number, unless
    the model wants text there."""
    settings = {}
    for change in changes:
        name, equals, value = change.partition("=")
        if not name or not equals:
            raise ValueError(f"--set {change}: write it as <name>=<value>")
        if name in ("model", "prompt", "size", "seed", "input"):
            raise ValueError(f"--set can't change the {name}: it has its own place (see `ai help`)")
        option = entry.get("options", {}).get(name, {})
        example = option.get("usual", next(iter(option.get("values", [])), None))
        settings[name] = value
        if not isinstance(example, str):
            with suppress(ValueError):
                settings[name] = json.loads(value)
    return settings


def describe(option: dict[str, Any], now: Any = None) -> str:
    """Its `about`, and what it is now or usually."""
    value = option.get("usual") if now is None else now
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, dict | list) else str(value)
    text = text if len(text) <= 24 else f"{text[:23]}…"
    said = f"({'usually' if now is None else 'now'} {text})" if value is not None and text.strip() else ""
    return f"{option.get('about', '')} {said}".strip()
