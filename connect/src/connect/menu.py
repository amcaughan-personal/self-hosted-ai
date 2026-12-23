"""`ai menu`: choose what to do from lists, made from what each model says it `does`. It ends in a
command, which then runs: an agent, or a session (session.py)."""

import os
import readline  # noqa: F401  (makes the arrow keys work in input())
import shlex
import shutil
import sys
import termios
import tty
from pathlib import Path
from typing import Any

from connect.actions import ACTIONS, can
from connect.catalog import makes, short_name
from connect.where import places, price, running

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
KEYS = {
    b"\x1b[A": "up", b"\x1bOA": "up", b"k": "up",
    b"\x1b[B": "down", b"\x1bOB": "down", b"j": "down",
    b"\r": "enter", b"\n": "enter", b"\x1b[C": "enter", b"\x1bOC": "enter",
    b"\x1b[D": "back", b"\x1bOD": "back", b"\x1b": "back", b"\x7f": "back",
    b"q": "quit", b"\x03": "quit", b"\x04": "quit", b"": "quit",
}  # fmt: skip


def choose(catalog: dict[str, Any], output: Path) -> list[str]:
    """The command for what the user chose, or nothing if they left. `output` is where pictures are saved."""
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("the menu needs a terminal (`ai help` lists the commands)")
    kinds = [kind for kind in KINDS if any(makes(catalog, name) == kind[0] for name in catalog["models"])]
    active = [  # not one that this menu has nothing for
        found
        for found in dict.fromkeys(running(catalog))
        if makes(catalog, found[0]) in [kind[0] for kind in KINDS]
    ]
    titles = [title for _, title, _ in kinds]
    titles += [f"Carry on with {short_name(catalog, name)}, running on {place}" for name, place in active]
    at = len(kinds) if active else 0
    try:
        while (at := pick("What would you like to do?", titles, at)) is not None:
            only = active[at - len(kinds)] if at >= len(kinds) else None
            kind = next(k for k in KINDS if k[0] == makes(catalog, only[0])) if only else kinds[at]
            chosen = _text(catalog, only, active) if kind[0] == "text" else None
            if kind[0] != "text":
                chosen = _make(catalog, output, kind[0], kind[2], only, active)
            if chosen:
                return chosen
    except KeyboardInterrupt, EOFError:
        print(file=sys.stderr)
    return []


def _text(catalog: dict[str, Any], only: Place | None, active: list[Place]) -> list[str] | None:
    models = {name: catalog["models"][name].get("about", "") for name in catalog["models"]}
    found = which_model(
        {n: about for n, about in models.items() if makes(catalog, n) == "text"}, catalog, only, active
    )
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
    prompt = input(f"{action.question}\n> ").strip()
    if not prompt:
        return None
    given = [action.flag, str(start), "--how", action.name] if start else []
    place = ["--model", short_name(catalog, found[0]), "--on", found[1]]
    print(
        f"The same without the menu:\n  ai {shlex.join([command, prompt, *given, *place])}\n", file=sys.stderr
    )
    return ["session", command, prompt, *given, *place]


def begin_with(output: Path, needs: str) -> Path | None:
    """A picture, a recording or lyrics: one made lately, or wherever the user says. None to go back."""
    made = [path for path in output.glob("*/*") if path.suffix in ENDINGS[needs]]
    recent = sorted(made, key=lambda path: path.stat().st_mtime, reverse=True)[:2]
    choices = [f"{path.parent.name}/{path.name}" for path in recent]
    row = pick(f"Which {needs}?", [*choices, "Another: type where it is"]) if recent else 0
    if row is None or row < len(recent):
        return None if row is None else recent[row]
    where = "Which text file are they in?" if needs == "lyrics" else "Where is it?"
    while typed := input(f"{where}\n> ").strip().strip("'\""):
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
    wheres = [_where(catalog, n, p) + (", running" if (n, p) in active else "") for n, p in found]
    names, width = max(len(short_name(catalog, n)) for n in models), max(map(len, wheres))
    rows = [
        f"{short_name(catalog, name):{names}}  {where:{width}}  {models[name]}".rstrip()
        for (name, _), where in zip(found, wheres, strict=True)
    ]
    row = pick("Which model?", rows) if len(rows) > 1 else 0
    return None if row is None else found[row]


def _where(catalog: dict[str, Any], name: str, place: str) -> str:
    cost = price(catalog, name, place)
    return f"{place}, {cost}" if cost else place


def pick(title: str, options: list[str], at: int = 0) -> int | None:
    """Which option was chosen with the arrow keys, or None to go back."""
    out = sys.stderr
    print(f"{title}  (arrows to move, Enter to choose, Esc to go back, q to leave)", file=out)
    width = shutil.get_terminal_size().columns - 4  # a longer line would wrap
    print("\n" * len(options), end="", file=out)
    while True:
        out.write(f"\x1b[{len(options)}A")
        for row, option in enumerate(options):
            line = f"> \x1b[7m{option[:width]}\x1b[0m" if row == at else f"  {option[:width]}"
            out.write(f"\r\x1b[K{line}\n")
        out.flush()
        match _key():
            case "up":
                at = (at - 1) % len(options)
            case "down":
                at = (at + 1) % len(options)
            case "enter":
                print(file=out)
                return at
            case "back":
                print(file=out)
                return None
            case "quit":
                raise KeyboardInterrupt


def _key() -> str:
    """The next key, without waiting for Enter."""
    terminal = sys.stdin.fileno()
    before = termios.tcgetattr(terminal)
    try:
        tty.setraw(terminal, termios.TCSADRAIN)
        return KEYS.get(os.read(terminal, 8), "")
    finally:
        termios.tcsetattr(terminal, termios.TCSADRAIN, before)
