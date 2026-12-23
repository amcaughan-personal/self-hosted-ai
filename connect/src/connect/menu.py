"""`ai menu`: choose what to do from lists. It ends in an ordinary command, which then runs."""

import os
import readline  # noqa: F401  (makes the arrow keys work in input())
import shlex
import shutil
import sys
import termios
import tty
from pathlib import Path
from typing import Any

from connect import ec2
from connect.catalog import makes, places

KINDS = [  # what a model makes, how the menu puts it, and the command and question for it
    ("text", "Chat or code, in this folder", "opencode", ""),
    ("images", "Picture", "image", "What should it show?"),
    ("speech", "Speech", "speech", "What should it say?"),
    ("video", "Video", "video", "What should happen in it?"),
]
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
    at = 0
    try:
        while (at := _pick("What would you like to make?", [kind[1] for kind in kinds], at)) is not None:
            made, title, command, question = kinds[at]
            found = _models(catalog, made)
            row = _pick(f"{title}: which model?", [label for *_, label in found])
            if row is None:
                continue
            model, place, _ = found[row]
            start = []
            if from_picture := catalog["models"][model].get("from_picture"):
                start = _start(output, from_picture == "only")
                if start is None:
                    continue
            if start and made == "images":
                question = "What should change?"
            what = [input(f"{question}\n> ").strip()] if question else []
            if what == [""]:
                continue
            chosen = [command, *what, *start, "--model", model, "--on", place]
            print(f"The same without the menu:\n  ai {shlex.join(chosen)}\n", file=sys.stderr)
            return chosen
    except KeyboardInterrupt, EOFError:
        print(file=sys.stderr)
    return []


def _start(output: Path, needed: bool) -> list[str] | None:
    """What to begin with: nothing, unless a picture is needed, or a picture. None to go back."""
    recent = sorted(output.glob("*/*.png"), key=lambda path: path.stat().st_mtime, reverse=True)[:8]
    choices = ["Only your words", "A picture: type where it is"]
    choices += [f"{path.parent.name}/{path.name}" for path in recent]
    row = _pick("Begin with?", choices[needed:])
    match row if row is None else row + needed:
        case None:
            return None
        case 0:
            return []
        case 1:
            picture = Path(input("Where is it?\n> ").strip().strip("'\"")).expanduser()
            if not picture.is_file():
                print(f"There's no picture at {picture}\n", file=sys.stderr)
                return None
        case row:
            picture = recent[row - 2]
    return ["--from", str(picture)]


def _models(catalog: dict[str, Any], made: str) -> list[tuple[str, str, str]]:
    """Each model that makes this, in each place it can run, and how to list it."""
    found = [
        (name, place, _where(name, model, place), model.get("about", ""))
        for name, model in catalog["models"].items()
        if makes(catalog, name) == made
        for place in places(catalog, name)
    ]
    names, wheres = (max(len(row[column]) for row in found) for column in (0, 2))
    return [
        (name, place, f"{name:{names}}  {where:{wheres}}  {about}".rstrip())
        for name, place, where, about in found
    ]


def _where(name: str, model: dict[str, Any], place: str) -> str:
    if place == "ec2" and "serve" in model:
        return f"ec2, {ec2.price(name, model['serve'])}"
    return place


def _pick(title: str, options: list[str], at: int = 0) -> int | None:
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
