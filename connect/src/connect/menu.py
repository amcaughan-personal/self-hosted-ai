"""`ai menu`: choose what to do from lists, made from what each model says it `does`. It ends in a
command, which then runs: an agent, or a session (session.py)."""

import readline  # noqa: F401  (makes the arrow keys work in input())
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from connect.actions import ACTIONS, can
from connect.catalog import makes, short_name
from connect.picker import pick
from connect.progress import DOT, working
from connect.where import PLACES, about, places, price, running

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


def choose(catalog: dict[str, Any], output: Path) -> list[str]:
    """The command for what the user chose, or nothing if they left. `output` is where pictures are saved."""
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("the menu needs a terminal (`ai help` lists the commands)")
    kinds = [kind for kind in KINDS if any(makes(catalog, name) == kind[0] for name in catalog["models"])]
    with working("Looking for what's running"):
        found = dict.fromkeys(running(catalog))
    active = [each for each in found if makes(catalog, each[0]) in [kind[0] for kind in KINDS]]
    titles = [title for _, title, _ in kinds]
    titles += [f"Carry on with {short_name(catalog, name)}, running on {place}" for name, place in active]
    at = len(kinds) if active else 0
    try:
        while (at := pick("What would you like to do?", titles, at)) is not None:
            if at >= len(kinds):
                chosen = _use(catalog, output, *active[at - len(kinds)])
            else:
                chosen = _with_a_model(catalog, output, kinds[at][0], active)
            if chosen:
                return chosen
    except KeyboardInterrupt, EOFError:
        print(file=sys.stderr)
    return []


def _with_a_model(catalog: dict[str, Any], output: Path, kind: str, active: list[Place]) -> list[str] | None:
    models = {
        n: entry.get("about", "") for n, entry in catalog["models"].items() if makes(catalog, n) == kind
    }
    is_a_choice = sum(len(places(catalog, name)) for name in models) > 1
    while found := which_model(catalog, models, active):
        chosen = _use(catalog, output, *found)
        if chosen or not is_a_choice:
            return chosen
    return None


def _use(catalog: dict[str, Any], output: Path, model: str, place: str) -> list[str] | None:
    """What to do with a model: asked only if there's a choice. None to go back."""
    kind, title, command = next(kind for kind in KINDS if kind[0] == makes(catalog, model))
    able, known = can(catalog, model), catalog["models"][model].get("about")
    actions = [action for action in ACTIONS if action.kind == kind and action.name in able]
    # Its note about each, unless that only says what the list of models did.
    rows = [(a.label, "" if able[a.name] == known else able[a.name]) for a in actions] or [(title, "")]
    if place in PLACES:
        rows.append(("Only run it, to use from other programs", ""))
    row = pick("What should it do?", rows) if len(rows) > 1 else 0
    where = ["--model", short_name(catalog, model), "--on", place]
    if row is None:
        return None
    if place in PLACES and row == len(rows) - 1:
        return ["serve", *where]
    if not actions:
        return [command, *where]

    action, start = actions[row], None
    if action.needs and not (start := begin_with(output, action.needs)):
        return None
    if not (prompt := typed(action.question)):
        return None
    given = [action.flag, str(start), "--how", action.name] if start else []
    same = shlex.join([command, prompt, *given, *where])
    print(f"The same without the menu:\n  ai {same}\n", file=sys.stderr)
    return ["session", command, prompt, *given, *where]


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
    catalog: dict[str, Any], models: dict[str, str], active: Sequence[Place] = ()
) -> Place | None:
    """Which model, and where. `models` has a few words about each."""
    found = [(name, place) for name in models for place in places(catalog, name)]
    found.sort(key=lambda each: each not in active)  # what's running needs no waiting
    rows = []
    for name, place in found:
        title, ready = about(place)
        ready = "running now" if (name, place) in active else ready
        rows.append((short_name(catalog, name), title, price(catalog, name, place), ready, models[name]))
    row = pick("Which model?", rows) if len(rows) > 1 else 0
    return None if row is None else found[row]
