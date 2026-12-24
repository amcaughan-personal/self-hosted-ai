import os
import pty
import sys
import time

import pytest

from connect.place import Up

CATALOG = {
    "backends": {"cloud": {}, "home": {}},
    "models": {
        "writer": {"hosted": {"cloud": {"id": "w1"}, "home": {"id": "w2"}}},
        "painter": {"makes": "images", "hosted": {"home": {"id": "p"}}, "about": "quick"},
        "sketcher": {
            "makes": "images",
            "does": {"new": "rough", "redraw": "in pencil"},
            "hosted": {"home": {"id": "s"}},
        },
        "director": {"makes": "video", "hosted": {"home": {"id": "d"}}, "does": ["new", "animate"]},
    },
}
UP, DOWN, LEFT, ENTER, ESC = "\x1b[A", "\x1b[B", "\x1b[D", "\r", "\x1b"


def press(*keys, catalog=CATALOG, up=()):
    """Run the menu in a real terminal and press these. Gives what it chose, and what was shown."""
    code = f"""
from connect import menu
from connect.place import Up
print("CHOSE", menu.choose({catalog}, {list(up)}, "What's up"))"""
    return in_a_terminal(code, *keys)


def in_a_terminal(code, *keys):
    process, terminal = pty.fork()
    if not process:  # a new program, because pytest has replaced this one's input and output
        os.execv(sys.executable, [sys.executable, "-c", code])
    shown = ""
    while "to leave" not in shown and "> " not in shown:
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


HOME = ["--on", "home"]


@pytest.mark.parametrize(
    ("keys", "chosen"),
    [
        ([DOWN, ENTER, DOWN, ENTER], ["opencode", "--model", "writer", *HOME]),
        ([ENTER, ENTER, ENTER], ["session", "image", "--model", "painter", *HOME]),
        # Up from the first is the last. One model that can do it, in one place, isn't asked about.
        ([ENTER, UP, ENTER], ["session", "video", "--model", "director", *HOME]),
        ([UP, ENTER], ["help"]),
        ([UP, UP, ENTER], ["backups"]),
        # Going back is the list before.
        ([ENTER, ENTER, LEFT, LEFT, UP, ENTER], ["help"]),
        ([ENTER, ENTER, LEFT, ENTER, DOWN, ENTER], ["session", "image", "--model", "sketcher", *HOME]),
        ([ENTER, ESC, ESC], []),
        ([ENTER, "q"], []),
        (["\x03"], []),
    ],
)
def test_the_menu_ends_in_a_command(keys, chosen):
    assert press(*keys)[0] == str(chosen)


def test_the_menu_shows_only_what_there_is():
    shown = press(ENTER, ENTER, "q")[1]
    assert "Make something                picture, video" in shown
    assert "Speech" not in shown and "Stop" not in shown
    assert "painter   home  ready now  quick" in shown


@pytest.mark.parametrize("ready", [True, False])
def test_what_is_up_comes_first_and_the_rest_stays_in_order(ready):
    up = [("home", Up("sketcher", ready, "$0.42 so far"))]
    chosen, shown = press(ENTER, up=up)
    assert chosen == str(["session", "image", "--model", "sketcher", *HOME])
    rows = ["Continue with sketcher" if ready else "Wait for sketcher", "Make something else"]
    rows += ["Chat or code", "Stop sketcher", "Check backups", "Help"]
    assert [shown.index(row) for row in rows] == sorted(shown.index(row) for row in rows)
    assert press(UP, UP, UP, ENTER, up=up)[0] == "['stop']"
    assert "running now" in press(DOWN, ENTER, ENTER, "q", up=up)[1]


def test_beginning_with_a_picture(tmp_path):
    for age, name in enumerate(["oldest", "old", "new"]):
        picture = tmp_path / "painter" / f"{name}.png"
        picture.parent.mkdir(exist_ok=True)
        picture.touch()
        os.utime(picture, (age, age))
    folder = tmp_path / "painter"
    begin = f"from pathlib import Path; from connect import menu; path = Path({str(tmp_path)!r}); "
    begin += "print('CHOSE', menu.begin_with(path, 'picture'))"
    chosen, shown = in_a_terminal(begin, ENTER)
    assert chosen == str(folder / "new.png")
    assert shown.index("painter/new.png") < shown.index("painter/old.png")
    assert "oldest.png" not in shown  # only the last two
    # A picture that isn't there is asked for again. Nothing at all goes back.
    chosen, shown = in_a_terminal(begin, UP, ENTER, "/no.png\r", f"{folder}/oldest.png\r")
    assert (chosen, "no picture at /no.png" in shown) == (str(folder / "oldest.png"), True)
    assert in_a_terminal(begin, UP, ENTER, "\r")[0] == "None"


def test_teaching_a_model(tmp_path):
    models = {"painter": CATALOG["models"]["painter"] | {"train": {"examples": ["pictures"]}}}
    catalog = {"backends": {"home": {}}, "output": str(tmp_path), "models": models}
    keys = [DOWN, ENTER, "/nowhere\r", f"{tmp_path}\r", "two words\r", "ink\r"]
    chosen, shown = press(*keys, catalog=catalog)
    assert chosen == str(["train", "painter", "ink", str(tmp_path)])
    assert "no folder /nowhere" in shown and "It has to be one word" in shown
    # One that's going on is first, and nothing else can be done with its server.
    folder = tmp_path / "painter/loras/ink"
    folder.mkdir(parents=True)
    (folder / ".training").write_text('{"id": "x", "arguments": ["painter", "ink", "here"]}')
    chosen, shown = press(ENTER, catalog=catalog, up=[("home", Up("painter-train", True, "$1"))])
    assert chosen == str(["train", "painter", "ink", "here"])
    assert "Go back to training ink" in shown and "Continue with" not in shown


@pytest.mark.parametrize(
    ("keys", "chosen"),
    [
        ([ENTER, ENTER], ["backup", "--all"]),
        ([ENTER, DOWN, ENTER], ["backup", "--all", "--to", "s3"]),
        ([DOWN, ENTER, UP, ENTER], ["backup", "brush", "--to", "mine"]),
        ([UP, ENTER, ENTER], ["backup", "brush/ink"]),
        ([DOWN, ENTER, LEFT, UP, ENTER, ENTER], ["backup", "--all"]),
    ],
)
def test_backing_something_up(keys, chosen):
    painter = CATALOG["models"]["painter"] | {
        "alias": "brush",
        "run": {"source": "x", "gpu_memory": 1},
        "loras": {"ink": {"source": "x"}},
    }
    storages = {"s3": {"at": "s3://bucket"}, "mine": {"at": "~/loras"}}
    catalog = CATALOG | {"models": CATALOG["models"] | {"painter": painter}, "storage": storages}
    assert press(UP, UP, UP, ENTER, *keys, catalog=catalog)[0] == str(chosen)
