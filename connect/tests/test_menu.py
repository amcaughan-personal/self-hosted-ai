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
        "sketcher": {
            "makes": "images",
            "does": {"new": "rough", "redraw": "in pencil"},
            "ids": {"home": "s"},
        },
        "director": {"makes": "video", "ids": {"home": "d"}, "does": ["new", "animate"]},
    },
}
UP, DOWN, LEFT, ENTER = "\x1b[A", "\x1b[B", "\x1b[D", "\r"


def press(*keys, output="/nowhere", catalog=CATALOG, active=()):
    """Run the menu in a real terminal and press these. Gives what it chose, and what was shown."""
    process, terminal = pty.fork()
    if not process:  # a new program, because pytest has replaced this one's input and output
        choose = f"menu.choose({catalog}, Path({str(output)!r}))"
        fake = f"menu.running = lambda _: iter({list(active)})"
        code = f"from pathlib import Path; from connect import menu; {fake}; print('CHOSE', {choose})"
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


HOME = ["--on", "home"]
PICTURE = [DOWN, ENTER]
VIDEO = [UP, ENTER]


@pytest.mark.parametrize(
    ("keys", "chosen"),
    [
        ([ENTER, DOWN, ENTER], ["opencode", "--model", "writer", *HOME]),
        ([*PICTURE, ENTER, "a fox\r"], ["session", "image", "a fox", "--model", "painter", *HOME]),
        # Up from the first is the last. One model that can do it, in one place, isn't asked about.
        ([*VIDEO, ENTER, "x\r"], ["session", "video", "x", "--model", "director", *HOME]),
        ([ENTER, "\x1b", "\x1b"], []),
        ([ENTER, "q"], []),
        (["\x03"], []),
        ([*VIDEO, ENTER, "\x03"], []),
    ],
)
def test_the_menu_ends_in_a_command(keys, chosen):
    assert press(*keys)[0] == str(chosen)


def test_a_model_that_doesnt_say_what_it_can_do_makes_new_things():
    catalog = CATALOG | {"models": {"director": {"makes": "video", "ids": {"home": "d"}}}}
    chosen = press(ENTER, "x\r", catalog=catalog)[0]
    assert chosen == str(["session", "video", "x", "--model", "director", *HOME])


def test_going_back_is_the_first_list_again():
    chosen, _ = press(*PICTURE, LEFT, ENTER, ENTER, "x\r")
    assert chosen == str(["session", "image", "x", "--model", "painter", *HOME])


def test_going_back_from_what_to_do_is_the_models_again():
    chosen, _ = press(*PICTURE, DOWN, ENTER, LEFT, ENTER, "x\r")
    assert chosen == str(["session", "image", "x", "--model", "painter", *HOME])


def test_a_model_can_be_run_for_other_programs():
    models = {
        "painter": {"makes": "images", "serve": {"gpu_memory": 48}},
        "writer": {"serve": {"gpu_memory": 48}},
    }
    catalog = {"backends": {"ec2": {}}, "models": models}
    for keys, name in (([ENTER], "writer"), ([DOWN, ENTER], "painter")):
        chosen, shown = press(*keys, DOWN, ENTER, catalog=catalog)
        assert chosen == str(["serve", "--model", name, "--on", "ec2"])
        assert "Only run it, to use from other programs" in shown


def test_the_menu_shows_only_what_the_models_can_do():
    shown = press(*PICTURE, DOWN, ENTER, LEFT, ENTER, "it's a fox\r")[1]
    assert "Redraw one in another style" in shown
    assert "Change only what I ask" not in shown  # no model here does
    assert "Speech" not in shown
    assert "painter   home  ready now  quick" in shown
    assert "in pencil" in shown
    assert """ai image 'it'"'"'s a fox' --model painter --on home""" in shown


def test_the_menu_needs_a_terminal(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    with pytest.raises(ValueError, match="needs a terminal"):
        menu.choose(CATALOG, Path())


def test_beginning_with_a_picture(tmp_path):
    for age, name in enumerate(["oldest", "old", "new"]):
        picture = tmp_path / "painter" / f"{name}.png"
        picture.parent.mkdir(exist_ok=True)
        picture.touch()
        os.utime(picture, (age, age))
    folder = tmp_path / "painter"

    def animated(picture):
        given = ["--from", str(picture), "--how", "animate", "--model", "director", *HOME]
        return str(["session", "video", "it runs", *given])

    animate = [*VIDEO, DOWN, ENTER]
    chosen, shown = press(*animate, ENTER, "it runs\r", output=tmp_path)
    assert chosen == animated(folder / "new.png")
    assert shown.index("painter/new.png") < shown.index("painter/old.png")
    chosen, _ = press(*animate, UP, ENTER, f"{folder}/old.png\r", "it runs\r", output=tmp_path)
    assert chosen == animated(folder / "old.png")
    assert "oldest.png" not in shown  # only the last two
    # A picture that isn't there is asked for again. Nothing at all goes back to the first list.
    typed = ["/no.png\r", f"{folder}/oldest.png\r", "it runs\r"]
    chosen, shown = press(*animate, UP, ENTER, *typed, output=tmp_path)
    assert (chosen, "no picture at /no.png" in shown) == (animated(folder / "oldest.png"), True)
    assert press(*animate, UP, ENTER, "\r", "q", output=tmp_path)[0] == "[]"


def test_whats_running_is_offered_first():
    chosen, shown = press(ENTER, ENTER, "x\r", active=[("sketcher", "home")])
    assert "Carry on with sketcher, running on home" in shown
    assert chosen == str(["session", "image", "x", "--model", "sketcher", *HOME])
    chosen, shown = press(UP, UP, ENTER, ENTER, ENTER, "x\r", active=[("sketcher", "home")])
    assert "running now" in shown
    assert chosen == str(["session", "image", "x", "--model", "sketcher", *HOME])


def test_a_song_asks_for_the_file_with_the_words(tmp_path):
    (tmp_path / "words.txt").write_text("[verse]")
    tune = {"makes": "music", "ids": {"home": "t"}, "does": ["new", "song"]}
    chosen, shown = press(
        *(ENTER, DOWN, ENTER, f"{tmp_path}/words.txt\r", "folk\r"),
        catalog=CATALOG | {"models": {"tune": tune}},
    )
    given = ["--lyrics", f"{tmp_path}/words.txt", "--how", "song", "--model", "tune", *HOME]
    assert chosen == str(["session", "music", "folk", *given])
    assert "Which text file are they in?" in shown
