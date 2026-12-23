import os
import pty
import sys
import time
from pathlib import Path

import pytest

from connect import menu

CATALOG = {
    "backends": {"cloud": {}, "home": {}},
    "models": {
        "writer": {"ids": {"cloud": "w1", "home": "w2"}},
        "painter": {"makes": "images", "ids": {"home": "p"}, "about": "quick"},
        "director": {"makes": "video", "ids": {"home": "d"}, "from_picture": True},
    },
}
UP, DOWN, LEFT, ENTER = "\x1b[A", "\x1b[B", "\x1b[D", "\r"


def press(*keys, output="/nowhere", catalog=CATALOG):
    """Run the menu in a real terminal and press these. Gives what it chose, and what was shown."""
    process, terminal = pty.fork()
    if not process:  # a new program, because pytest has replaced this one's input and output
        choose = f"menu.choose({catalog}, Path({str(output)!r}))"
        code = f"from pathlib import Path; from connect import menu; print('CHOSE', {choose})"
        os.execv(sys.executable, [sys.executable, "-c", code])
    shown = ""
    while "q to leave" not in shown:
        shown += os.read(terminal, 9999).decode()
    for key in keys:
        os.write(terminal, key.encode())
        time.sleep(0.05)  # a person's keys don't arrive together
    while True:
        try:
            shown += os.read(terminal, 9999).decode()
        except OSError:  # it has ended
            break
    os.waitpid(process, 0)
    os.close(terminal)
    return shown.split("CHOSE ")[-1].strip(), shown


@pytest.mark.parametrize(
    ("keys", "chosen"),
    [
        ([ENTER, DOWN, ENTER], ["opencode", "--model", "writer", "--on", "home"]),
        ([DOWN, ENTER, ENTER, "a fox\r"], ["image", "a fox", "--model", "painter", "--on", "home"]),
        # Up from the first is the last. Back from the models is the first list again.
        ([UP, ENTER, LEFT, UP, ENTER, ENTER, "x\r"], ["image", "x", "--model", "painter", "--on", "home"]),
        ([ENTER, "\x1b", "\x1b"], []),
        ([ENTER, "q"], []),
        (["\x03"], []),
        ([DOWN, ENTER, ENTER, "\x03"], []),
    ],
)
def test_the_menu_ends_in_a_command(keys, chosen):
    assert press(*keys)[0] == str(chosen)


def test_the_menu_shows_what_there_is():
    shown = press(DOWN, ENTER, ENTER, "it's a fox\r")[1]
    assert "painter  home  quick" in shown
    assert "Speech" not in shown  # nothing here makes it
    assert """ai image 'it'"'"'s a fox' --model painter --on home""" in shown


def test_the_menu_needs_a_terminal(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(ValueError, match="needs a terminal"):
        menu.choose(CATALOG, Path())


def test_a_video_can_begin_with_a_picture(tmp_path):
    for age, name in enumerate(["old", "new"]):
        picture = tmp_path / "painter" / f"{name}.png"
        picture.parent.mkdir(exist_ok=True)
        picture.touch()
        os.utime(picture, (age, age))
    folder, end = tmp_path / "painter", ["--model", "director", "--on", "home"]
    video = [UP, ENTER, ENTER]
    chosen, shown = press(*video, DOWN, DOWN, ENTER, "it runs\r", output=tmp_path)
    assert chosen == str(["video", "it runs", "--from", str(folder / "new.png"), *end])
    assert shown.index("painter/new.png") < shown.index("painter/old.png")
    chosen, _ = press(*video, DOWN, ENTER, f"{folder}/old.png\r", "it runs\r", output=tmp_path)
    assert chosen == str(["video", "it runs", "--from", str(folder / "old.png"), *end])
    assert press(*video, ENTER, "it runs\r", output=tmp_path)[0] == str(["video", "it runs", *end])
    # A picture that isn't there: back to the first list, then leave.
    chosen, shown = press(*video, DOWN, ENTER, "/no.png\r", "q", output=tmp_path)
    assert (chosen, "no picture at /no.png" in shown) == ("[]", True)


def test_a_model_that_only_changes_pictures_needs_one(tmp_path):
    picture = tmp_path / "fox.png"
    picture.touch()
    painter = CATALOG["models"]["painter"] | {"from_picture": "only"}
    catalog = CATALOG | {"models": CATALOG["models"] | {"painter": painter}}
    chosen, shown = press(DOWN, ENTER, ENTER, ENTER, f"{picture}\r", "make it blue\r", catalog=catalog)
    end = ["--model", "painter", "--on", "home"]
    assert chosen == str(["image", "make it blue", "--from", str(picture), *end])
    assert ("Only your words" in shown, "What should change?" in shown) == (False, True)
