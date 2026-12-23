"""A list to choose from with the arrow keys, at any size of terminal.

It has the screen to itself while it's open, and is drawn again whenever the size changes. If a row is
too wide, its last columns are left out, and are shown under the list for the row that's chosen.
"""

import os
import select
import sys
import termios
import textwrap
import tty

from connect.progress import DOT

KEYS = {
    b"\x1b[A": "up", b"\x1bOA": "up", b"k": "up",
    b"\x1b[B": "down", b"\x1bOB": "down", b"j": "down",
    b"\r": "enter", b"\n": "enter", b"\x1b[C": "enter", b"\x1bOC": "enter",
    b"\x1b[D": "back", b"\x1bOD": "back", b"\x1b": "back", b"\x7f": "back",
    b"q": "quit", b"\x03": "quit", b"\x04": "quit", b"": "quit",
}  # fmt: skip
HINTS = ("Arrows to move, Enter to choose, Esc to go back, q to leave", "Enter, Esc, q to leave")
LEAST = 16  # letters of the last column that are worth showing
OPEN, CLOSE = "\x1b[?1049h\x1b[?25l", "\x1b[?25h\x1b[?1049l"  # a screen of its own, without a cursor

Row = str | tuple[str, ...]  # a row's columns


def pick(title: str, options: list[Row], at: int = 0) -> int | None:
    """Which option was chosen, or None to go back."""
    rows = [(option,) if isinstance(option, str) else option for option in options]
    terminal = sys.stdin.fileno()
    before = termios.tcgetattr(terminal)
    sys.stderr.write(OPEN)
    try:
        tty.setraw(terminal, termios.TCSADRAIN)
        while True:
            size = _size()
            sys.stderr.write("\x1b[H\x1b[J" + "\r\n".join(draw(title, rows, at, *size)))
            sys.stderr.flush()
            match _key(terminal, size):
                case "up":
                    at = (at - 1) % len(rows)
                case "down":
                    at = (at + 1) % len(rows)
                case "enter":
                    break
                case "back":
                    return None
                case "quit":
                    raise KeyboardInterrupt
    finally:
        termios.tcsetattr(terminal, termios.TCSADRAIN, before)
        sys.stderr.write(CLOSE)
        sys.stderr.flush()
    print(f"{DOT} {title} \x1b[1m{rows[at][0]}\x1b[0m", file=sys.stderr)
    return at


def draw(title: str, rows: list[tuple[str, ...]], at: int, width: int, height: int) -> list[str]:
    """The lines of the screen. None is wider than it, and there are never too many."""
    width = max(width, 10) - 1  # some terminals go to the next line after the last letter
    shown, hidden = fit(rows, width - 2)
    above = [*textwrap.wrap(title, width), ""]
    hint = next((hint for hint in HINTS if len(hint) <= width), "")
    # As much room as the longest needs, so that the list doesn't jump about.
    most = max(len(textwrap.wrap(text, width - 2)) for text in hidden)
    details = textwrap.wrap(hidden[at], width - 2)
    below = ["", *(f"  {line}" for line in details), *[""] * (most - len(details)), *([""] if most else [])]
    room = height - len(above) - len(below) - 1
    if room < min(3, len(rows)):  # a very low window: only the list
        above, below, room, hint = [], [], height, ""
    first = min(max(at - room // 2, 0), max(len(rows) - room, 0))
    lines = [
        f"> \x1b[7m{line}\x1b[0m" if row == at else f"  {line}"
        for row, line in enumerate(shown)
        if first <= row < first + room
    ]
    return [*above, *lines, *below, *([f"\x1b[2m{hint}\x1b[0m"] if hint else [])]


def fit(rows: list[tuple[str, ...]], width: int) -> tuple[list[str], list[str]]:
    """Each row as a line that's no wider than this, and what had to be left out of each. Only the first
    and last columns are ever cut short: half a price would be misleading."""
    widths = [max(map(len, column)) for column in zip(*rows, strict=True)]
    room, kept = width, 0
    for number, wide in enumerate(widths):
        gap = 2 if number and wide else 0
        is_last = number == len(widths) - 1
        if number and wide + gap > room and not (is_last and room - gap >= LEAST):
            break
        widths[number] = min(wide, room - gap)
        room -= widths[number] + gap
        kept += 1
    shown, hidden = [], []
    for row in rows:
        cells = [_cut(text, wide) for text, wide in zip(row[:kept], widths, strict=False)]
        cells = [f"{cell:{wide}}" for cell, wide in zip(cells, widths, strict=False) if wide]
        shown.append("  ".join(cells).rstrip())
        out = [text for number, text in enumerate(row) if number >= kept or len(text) > widths[number]]
        hidden.append(", ".join(filter(None, out)))
    return shown, hidden


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1].rstrip() + "…"


def _size() -> tuple[int, int]:
    try:
        width, height = os.get_terminal_size(sys.stderr.fileno())
    except OSError:
        width = height = 0
    return width or 80, height or 24


def _key(terminal: int, size: tuple[int, int]) -> str:
    """The next key, or nothing if the terminal's size has changed."""
    while not select.select([terminal], [], [], 0.2)[0]:
        if _size() != size:
            return ""
    key = os.read(terminal, 1)
    if key == b"\x1b" and select.select([terminal], [], [], 0.02)[0]:  # an arrow is three letters
        key += os.read(terminal, 2)
    return KEYS.get(key, "")
