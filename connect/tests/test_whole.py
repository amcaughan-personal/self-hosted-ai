"""The menu from start to finish, as a person at a terminal would use it, with a pretend AWS and model
server. So everything but those two is tested together, for free and in seconds."""

import os
import pty
import select
import shutil
import signal
import subprocess
import time

import pytest
from aws import environment, install
from folders import write
from pretend import Server

SERVE = {"source": "a/b@c", "serve": {"gpu_memory": 48}}
CATALOG = {
    "models": {
        "painter": SERVE | {"makes": "images", "default": True, "does": ["new", "redraw"]},
        "sketcher": SERVE | {"makes": "images"},
        "director": SERVE
        | {
            "makes": "video",
            "does": ["new", "animate"],
            "choices": {"seconds": [2, 5]},
            "settings": {"seconds": 5, "size": "64x64"},
        },
        "reader": SERVE | {"makes": "speech"},
    },
}
DOWN, ENTER = b"\x1b[B", b"\r"


class Terminal:
    """`ai` in a terminal of its own."""

    def __init__(self, command, env):
        self.screen, theirs = pty.openpty()
        self.process = subprocess.Popen(
            command, env=env | {"COLUMNS": "120"}, stdin=theirs, stdout=theirs, stderr=theirs
        )
        os.close(theirs)
        self.unread, self.said = b"", ""

    def see(self, text, seconds=15):
        """Wait until it says this, from where the last one was."""
        end = time.time() + seconds
        while text.encode() not in self.unread:
            assert time.time() < end and self._read(), f"never said {text!r}:\n{self.said}"
        self.unread = self.unread.split(text.encode(), 1)[1]

    def keys(self, *keys):
        for key in keys:
            os.write(self.screen, key)
            time.sleep(0.05)  # or two could be read as one

    def choose(self, title, row=0):
        self.see(title)
        self.see("to leave")
        self.keys(*[DOWN] * row, ENTER)

    def type(self, text):
        self.see("> ")
        self.keys(text.encode() + b"\r")

    def end(self):
        while self._read():
            pass
        return self.process.wait(timeout=15)

    def _read(self):
        try:
            ready = select.select([self.screen], [], [], 15)[0]
            new = os.read(self.screen, 9999) if ready else b""
        except OSError:  # it has ended
            new = b""
        self.unread += new
        self.said += new.decode(errors="replace")
        return new


@pytest.fixture
def server(tmp_path):
    def model():
        machine = tmp_path / "machine"
        return machine.read_text().split()[2] if machine.exists() else None

    server = Server(model)
    install(tmp_path)
    (tmp_path / "console").write_text("stage: loading the model\n")
    backends = {"ec2": {"base_url": server.address}}
    write(tmp_path, CATALOG | {"backends": backends, "output": str(tmp_path / "out")})
    for name in CATALOG["models"]:
        (tmp_path / "models" / name / "Dockerfile").touch()
    yield server
    server.close()


@pytest.fixture
def ai(server, tmp_path):
    opened = []

    def start(*command):
        opened.append(Terminal([shutil.which("ai"), *command], environment(tmp_path)))
        return opened[-1]

    yield start
    for terminal in opened:
        os.close(terminal.screen)
        terminal.process.terminate()  # which also closes its tunnel
        terminal.process.wait(timeout=15)


def made(tmp_path):
    return sorted(str(path.parent.name) for path in (tmp_path / "out").glob("*/*"))


def test_pictures_from_two_models_then_delete_the_machine(ai, server, tmp_path):
    you = ai("menu")
    you.choose("What would you like to do?")  # a picture
    you.choose("Which model?")
    you.choose("What should it do?")  # a new one
    you.type("a red fox")
    you.see("Rent a machine for it? It's $1.86 an hour")
    you.keys(b"y\r")
    you.see("It will be deleted at")
    you.see("loading the model")
    you.see("took")
    assert (tmp_path / "timers/self-hosted-ai-gpu-stop-i-0abc").exists()

    you.type("/redraw in oils")
    you.see("took")
    you.type("/undo")
    you.see("Back to a-red-fox")
    you.type("/model")
    you.see("sketcher does something else: make a new one")
    you.type("")  # never mind
    you.type("/new a blue fox")
    you.see("took")
    you.type("/model")  # the only other one that can
    you.choose("sketcher needs its own machine ($1.86 an hour)")
    you.see("Deleted i-0abc")
    you.see("for sketcher")
    you.see("took")

    you.type("/quit")
    you.choose("The rented machine", 1)
    you.see("Deleted i-0abc")
    assert you.end() == 0
    assert [(model, path) for model, path, _ in server.asked] == [
        ("painter", "/images/generations"),
        ("painter", "/images/edits"),
        ("painter", "/images/generations"),
        ("sketcher", "/images/generations"),
    ]
    assert "a blue fox" in server.asked[-1][2]  # it carried on with the last request
    assert made(tmp_path) == ["painter", "painter", "painter", "sketcher"]
    assert not (tmp_path / "machine").exists()
    assert not list((tmp_path / "timers").iterdir())


def test_a_video_that_fails_leaves_the_session_open(ai, server, tmp_path):
    server.fail = True
    you = ai("menu")
    you.choose("What would you like to do?", 2)
    you.choose("What should it do?")
    you.type("a red fox runs")
    you.see("[y/N]")
    you.keys(b"y\r")
    you.see("couldn't make it: it ran out of memory")
    you.type("/seconds 2")
    you.see("seconds: 2")
    you.type("/again")
    you.see("took")
    you.type("/quit")
    you.choose("The rented machine")  # leave it running
    you.see("still running, at $1.86 an hour")
    assert you.end() == 0
    assert made(tmp_path) == ["director"]
    assert (tmp_path / "machine").exists() and list((tmp_path / "timers").iterdir())


def test_a_model_is_run_for_other_programs_once_the_user_agrees(ai, server, tmp_path):
    you = ai("menu")
    you.choose("What would you like to do?")
    you.choose("Which model?")
    you.choose("What should it do?", 2)
    you.see("[y/N]")
    assert not (tmp_path / "machine").exists()
    you.keys(b"y\r")
    you.see(f"address {server.address}, model painter")
    you.process.send_signal(signal.SIGINT)  # Ctrl-C
    you.see("still running, at $1.86 an hour")
    assert you.end() == 130


def test_saying_no_rents_nothing(ai, server, tmp_path):
    you = ai("speech", "Hello.")
    you.see("[y/N]")
    you.keys(b"n\r")
    assert you.end() == 1
    assert not (tmp_path / "machine").exists() and not server.asked
