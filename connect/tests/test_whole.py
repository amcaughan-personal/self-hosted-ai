"""The menu from start to finish, as a person at a terminal would use it, with a pretend AWS and model
server. So everything but those two is tested together, for free and in seconds."""

import contextlib
import os
import pty
import select
import shutil
import signal
import socket
import subprocess
import time
from pathlib import Path

import pytest
from aws import disconnect, environment, install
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
        terminal.process.terminate()
        terminal.process.wait(timeout=15)
    disconnect(tmp_path)


@pytest.fixture
def script(server, tmp_path):
    """`ai` without a person."""

    def run(*command):
        return subprocess.run(
            [shutil.which("ai"), *command],
            env=environment(tmp_path),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )

    yield run
    disconnect(tmp_path)


def connected(tmp_path):
    """Whether a tunnel's process is open for this test."""
    for folder in Path("/proc").glob("[0-9]*"):
        with contextlib.suppress(OSError):
            is_tunnel = (folder / "cmdline").read_bytes() == b"/bin/sleep\x0060\x00"
            if is_tunnel and f"STATE={tmp_path}\0".encode() in (folder / "environ").read_bytes():
                return True
    return False


def made(tmp_path):
    return sorted(str(path.parent.name) for path in (tmp_path / "out").glob("*/*"))


def test_a_session_from_the_menu_then_back_to_it(ai, server, tmp_path):
    you = ai()
    you.choose("Nothing is running")  # make something
    you.choose("What do you want to make?")  # a picture
    you.choose("Which model?")
    you.see("Rent a machine for painter? It's $1.86 an hour")
    you.keys(b"y\r")
    you.see("It will be deleted at")
    you.see("loading the model")
    you.see("painter is up")
    you.type("a red fox")
    you.see("took")
    you.see("the machine: $")
    you.type("/redraw in oils")
    you.see("took")
    you.type("/quit")
    you.choose("You're leaving painter")  # keep it
    you.see("painter is up: $")
    you.see("Stop it: ai stop")
    assert you.end() == 0
    assert (tmp_path / "timers/self-hosted-ai-gpu-stop-i-0abc").exists()
    assert connected(tmp_path)  # though its terminal is closed

    you = ai()
    you.see("painter is up: $")
    you.choose("Continue with painter")
    you.type("a blue fox")
    you.see("took")
    you.type("/stop")
    you.see("Deleted i-0abc")
    assert you.end() == 0
    assert "leaving" not in you.said
    asked = [path.removeprefix("/images/") for _, path, _ in server.asked]
    assert asked == ["generations", "edits", "generations"]
    assert made(tmp_path) == ["painter"] * 3
    assert not (tmp_path / "machine").exists() and not list((tmp_path / "timers").iterdir())
    assert not connected(tmp_path)


def test_a_video_that_fails_leaves_the_session_open(ai, server, tmp_path):
    server.fail = True
    you = ai("start", "director")
    you.see("[y/N]")
    you.keys(b"y\r")
    you.see(f"address {server.address}, model director")
    assert you.end() == 0
    you = ai()
    you.choose("director is up")
    you.type("a red fox runs")
    you.see("couldn't make it: it ran out of memory")
    you.type("/seconds 2")
    you.see("seconds: 2")
    you.type("/again")
    you.see("took")
    you.type("/quit")
    you.choose("You're leaving director", 1)
    you.see("Deleted i-0abc")
    assert you.end() == 0
    assert made(tmp_path) == ["director"]


def test_saying_no_rents_nothing(ai, server, tmp_path):
    for command in (("speech", "Hello."), ("start", "reader")):
        you = ai(*command)
        you.see("[y/N]")
        you.keys(b"n\r")
        assert you.end() == 1
    assert not (tmp_path / "machine").exists() and not server.asked


def test_ctrl_c_leaves_it_to_start_by_itself(ai, server, tmp_path):
    server.loading = 10_000
    you = ai("start", "painter")
    you.see("[y/N]")
    you.keys(b"y\r")
    you.see("loading the model")
    you.process.send_signal(signal.SIGINT)
    you.see("painter is still starting. `ai` comes back to it")
    assert you.end() == 130
    assert connected(tmp_path)
    server.loading = 0
    you = ai()
    you.choose("Continue with painter")
    you.type("a fox")
    you.see("took")


def test_a_script_agrees_to_pay_beforehand(script, server, tmp_path):
    assert "which model? One of: painter" in script("start").stderr
    refused = script("start", "painter")
    assert "add --rent <most dollars>" in refused.stderr and refused.returncode == 1
    assert "too little" in script("start", "painter", "--rent", "0.5").stderr
    assert not (tmp_path / "machine").exists()

    done = script("start", "painter", "--rent", "2")
    assert "at most about $2.00" in done.stdout and done.returncode == 0  # its deadline sees to that
    assert "painter is up" in script("status").stdout == script().stdout
    made_one = script("image", "a fox")
    assert made_one.stdout.strip().endswith(".png") and "Stop it: ai stop" in made_one.stderr
    assert "painter is up there" in script("start", "reader", "--rent", "2").stderr
    assert script("stop").returncode == 0
    assert not (tmp_path / "machine").exists()
    assert "Nothing is running" in script("stop").stdout


def test_exec_stops_only_what_it_started(script, server, tmp_path):
    rent = ("exec", "painter", "--rent", "2", "--")
    done = script(*rent, "ai", "image", "a fox")
    assert ".png" in done.stdout and "Deleted i-0abc" in done.stdout and done.returncode == 0
    assert not (tmp_path / "machine").exists()
    for command, code in ((("sh", "-c", "exit 7"), 7), (("no-such-program",), 1)):
        assert script(*rent, *command).returncode == code
        assert not (tmp_path / "machine").exists()

    script("start", "painter", "--rent", "2")
    assert "Deleted" not in script(*rent, "true").stdout
    assert (tmp_path / "machine").exists()
    assert script("exec", "reader", "--rent", "2", "--", "true").returncode == 1
    assert (tmp_path / "machine").exists()


@pytest.mark.parametrize(("key", "stays"), [(b"n", True), (b"\x03", True), (b"\r", False), (b"", False)])
def test_stopping_something_busy_can_be_objected_to(ai, script, server, tmp_path, key, stays):
    script("start", "painter", "--rent", "2")
    server.busy = True
    you = ai("stop")
    you.see("in the middle of something")
    you.see("Stopping painter in 10 s")
    if key == b"\x03":
        you.process.send_signal(signal.SIGINT)
    elif key:
        you.keys(key)
    you.see("Kept" if stays else "Deleted i-0abc")
    assert you.end() == stays
    assert (tmp_path / "machine").exists() == stays


def test_a_result_thats_still_arriving_counts_as_busy(ai, script, server):
    script("start", "painter", "--rent", "2")
    port = int(server.address.removesuffix("/v1").rpartition(":")[2])
    with socket.create_connection(("localhost", port)):
        you = ai("stop")
        you.see("in the middle of something")
        you.keys(b"n")
        assert you.end() == 1
    you = ai("stop")
    you.see("Deleted i-0abc")
    assert "in the middle" not in you.said


def test_stopping_that_fails_says_that_it_still_runs(script, server, tmp_path):
    script("start", "painter", "--rent", "2")
    aws = (tmp_path / "aws").read_text()
    (tmp_path / "aws").write_text(aws.replace("  terminate-instances)", "  terminate-instances) exit 1;"))
    failed = script("stop")
    assert "IT'S STILL RUNNING" in failed.stderr and failed.returncode == 1
    (tmp_path / "aws").write_text("#!/bin/sh\necho expired >&2\nexit 1\n")
    disconnect(tmp_path)
    while connected(tmp_path):
        time.sleep(0.05)
    failed = script("stop")
    assert "COULDN'T CHECK" in failed.stderr and failed.returncode == 1


def test_a_machine_that_deleted_itself_is_forgotten(script, server, tmp_path):
    script("start", "painter", "--rent", "2")
    (tmp_path / "machine").unlink()
    end = time.time() + 15
    while script("status").stdout != "Nothing is running.\n":
        assert time.time() < end
    assert not connected(tmp_path)
    assert not (tmp_path / "state/self-hosted-ai/ec2.json").exists()
