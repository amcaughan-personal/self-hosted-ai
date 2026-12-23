"""`ai menu`: choose what to do from lists, made from what each model says it `does`. It ends in a
command, which then runs: an agent, or a session (session.py)."""

import readline  # noqa: F401  (makes the arrow keys work in input())
import shlex
import sys
from pathlib import Path
from typing import Any

from connect.actions import ACTIONS, can
from connect.catalog import makes, short_name
from connect.picker import pick
from connect.progress import DOT, working
from connect.where import about, places, price, running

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
            only = active[at - len(kinds)] if at >= len(kinds) else None
            kind = next(k for k in KINDS if k[0] == makes(catalog, only[0])) if only else kinds[at]
            if kind[0] == "text":
                chosen = _text(catalog, only, active)
            else:
                chosen = _make(catalog, output, kind[0], kind[2], only, active)
            if chosen:
                return chosen
    except KeyboardInterrupt, EOFError:
        print(file=sys.stderr)
    return []


def _text(catalog: dict[str, Any], only: Place | None, active: list[Place]) -> list[str] | None:
    models = {
        name: entry.get("about", "")
        for name, entry in catalog["models"].items()
        if makes(catalog, name) == "text"
    }
    found = which_model(models, catalog, only, active)
    return ["opencode", "--model", found[0], "--on", found[1]] if found else None


def _make(
    catalog: dict[str, Any], output: Path, kind: str, command: str, only: Place | None, active: list[Place]
) -> list[str] | None:
    """What to do, with what, by which model: each only if there's a choice."""
    models = [only[0]] if only else [name for name in catalog["models"] if makes(catalog, name) == kind]
    able = {a: {n: can(catalog, n)[a.name] for n in models if a.name in can(catalog, n)} for a in ACTIONS}
    actions = [action for action in ACTIONS if action.kind == kind and able[action]]
    row = pick("How?", [action.label for action in actions]) if len(actions) > 1 else 0
    if row is None:
        return None
    action, start = actions[row], None
    if action.needs and not (start := begin_with(output, action.needs)):
        return None
    if not (found := which_model(able[action], catalog, only, active)):
        return None
    prompt = _type(action.question)
    if not prompt:
        return None
    given = [action.flag, str(start), "--how", action.name] if start else []
    place = ["--model", short_name(catalog, found[0]), "--on", found[1]]
    print(
        f"The same without the menu:\n  ai {shlex.join([command, prompt, *given, *place])}\n", file=sys.stderr
    )
    return ["session", command, prompt, *given, *place]


def _type(question: str) -> str:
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
    while typed := _type(where).strip("'\""):
        path = Path(typed).expanduser()
        if path.is_file():
            return path
        print(f"There's no {needs} at {path}", file=sys.stderr)
    return None


def which_model(
    models: dict[str, str], catalog: dict[str, Any], only: Place | None, active: list[Place]
) -> Place | None:
    """Which model, and where. `models` has a few words about each."""
    found = [
        (name, place) for name in models for place in places(catalog, name) if only in (None, (name, place))
    ]
    found.sort(key=lambda each: each not in active)  # what's running needs no waiting
    rows = []
    for name, place in found:
        title, ready = about(place)
        ready = "running now" if (name, place) in active else ready
        rows.append((short_name(catalog, name), title, price(catalog, name, place), ready, models[name]))
    row = pick("Which model?", rows) if len(rows) > 1 else 0
    return None if row is None else found[row]
