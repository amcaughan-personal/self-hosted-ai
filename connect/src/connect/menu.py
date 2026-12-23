"""What `ai` opens by itself: choose what to do from lists. It ends in a command, which then runs: an agent,
or a session (session.py). It depends on what's up, which control.py finds out."""

import readline  # noqa: F401  (makes the arrow keys work in input())
import sys
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

from connect.catalog import makes, short_name
from connect.picker import pick
from connect.place import Up
from connect.progress import DOT
from connect.where import about, places, price

Place = tuple[str, str]  # a model, and the backend it's on
KINDS = [  # what a model makes, how the menu puts it, and its command
    ("text", "Chat or code, in this folder", "opencode"),
    ("images", "Picture", "image"),
    ("speech", "Speech", "speech"),
    ("music", "Music", "music"),
    ("video", "Video", "video"),
]
ENDINGS = {
    "picture": (".png", ".jpg", ".jpeg", ".webp"),
    "recording": (".wav", ".mp3"),
    "lyrics": (".txt",),
}


def choose(catalog: dict[str, Any], up: list[tuple[str, Up]], title: str) -> list[str]:
    """The command for what the user chose, or nothing if they left. `up` is what's running.

    The rows are always in this order, whatever is left out, and the first never costs or deletes anything:
    people press Enter without looking."""
    kinds = [kind for kind in KINDS if any(makes(catalog, name) == kind[0] for name in catalog["models"])]
    making = [kind for kind in kinds if kind[0] != "text"]
    writing = [kind for kind in kinds if kind[0] == "text"]
    rows: list[tuple[str, str, Callable[[], list[str] | None]]] = []
    for place, each in up:
        name = short_name(catalog, each.model)
        carry_on = partial(_use, catalog, each.model, place)
        if makes(catalog, each.model) in [kind[0] for kind in KINDS]:
            rows.append((f"Continue with {name}" if each.ready else f"Wait for {name}", "", carry_on))
    if making:
        hint = ", ".join(title.lower() for _, title, _ in making)
        what = "Make something else" if rows else "Make something"
        rows.append((what, hint, lambda: _something(catalog, making, up)))
    if writing:
        rows.append((writing[0][1], "ai opencode", lambda: _something(catalog, writing, up)))
    if up:
        names = " and ".join(short_name(catalog, each.model) for _, each in up)
        rows.append((f"Stop {names}", "ai stop", lambda: ["stop"]))
    rows.append(("Check backups", "ai backups", lambda: ["backups"]))
    rows.append(("Help", "ai help", lambda: ["help"]))
    at: int | None = 0
    try:
        while (at := pick(title, [row[:2] for row in rows], at)) is not None:
            if chosen := rows[at][2]():
                return chosen
    except KeyboardInterrupt, EOFError:
        print(file=sys.stderr)
    return []


def _something(
    catalog: dict[str, Any], kinds: list[tuple[str, str, str]], up: list[tuple[str, Up]]
) -> list[str] | None:
    """Which kind, if there's a choice, and which model. None to go back."""
    at: int | None = 0
    while len(kinds) == 1 or (at := pick("What do you want to make?", [k[1] for k in kinds], at)) is not None:
        models = {
            name: entry.get("about", "")
            for name, entry in catalog["models"].items()
            if makes(catalog, name) == kinds[at][0]
        }
        found = which_model(catalog, models, [(each.model, place) for place, each in up])
        if found and (chosen := _use(catalog, *found)):
            return chosen
        if len(kinds) == 1 or sum(len(places(catalog, name)) for name in models) == 1:
            return None
    return None


def _use(catalog: dict[str, Any], model: str, place: str) -> list[str]:
    command = next(kind[2] for kind in KINDS if kind[0] == makes(catalog, model))
    where = ["--model", short_name(catalog, model), "--on", place]
    return ["opencode", *where] if command == "opencode" else ["session", command, *where]


def typed(question: str) -> str:
    print(f"{DOT} {question}", file=sys.stderr)  # input() would garble the colour
    return input("> ").strip()


def begin_with(output: Path, needs: str) -> Path | None:
    """A picture, a recording or lyrics: one made lately, or wherever the user says. None to go back."""
    made = [path for path in output.glob("*/*") if path.suffix in ENDINGS[needs]]
    recent = sorted(made, key=lambda path: path.stat().st_mtime, reverse=True)[:2]
    choices = [f"{path.parent.name}/{path.name}" for path in recent]
    row = pick(f"Which {needs}?", [*choices, "Another: type where it is"]) if recent else 0
    if row is None or row < len(recent):
        return None if row is None else recent[row]
    where = "Which text file are they in?" if needs == "lyrics" else "Where is it?"
    while answer := typed(where).strip("'\""):
        path = Path(answer).expanduser()
        if path.is_file():
            return path
        print(f"There's no {needs} at {path}", file=sys.stderr)
    return None


def which_model(
    catalog: dict[str, Any],
    models: dict[str, str],
    active: Sequence[Place] = (),
    only: Sequence[str] = (),
) -> Place | None:
    """Which model, and where, or `only` in some places. `models` has a few words about each."""
    found = [(name, place) for name in models for place in places(catalog, name) if place in only or not only]
    found.sort(key=lambda each: each not in active)  # what's running needs no waiting
    rows = []
    for name, place in found:
        title, ready = about(place)
        ready = "running now" if (name, place) in active else ready
        rows.append((short_name(catalog, name), title, price(catalog, name, place), ready, models[name]))
    row = pick("Which model?", rows) if len(rows) > 1 else 0
    return None if row is None else found[row]
