import fcntl
import os
import pty
import struct
import subprocess
import sys
import termios

SCRIPT = """
import time
from connect.progress import working
with working("Waiting for a model with a rather long name") as line:
    time.sleep(0.4)
    line.say("loading")
    time.sleep(0.4)
print("done")
"""


def test_it_turns_leaves_no_trace_and_never_wraps():
    process, terminal = pty.fork()
    if not process:
        os.execv(sys.executable, [sys.executable, "-c", SCRIPT])
    fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 20, 0, 0))
    shown = ""
    while True:
        try:
            shown += os.read(terminal, 9999).decode()
        except OSError:
            break
    os.waitpid(process, 0)
    os.close(terminal)
    drawn = [part for part in shown.split("\r\x1b[K") if part]
    assert {part[0] for part in drawn if "Waiting" in part} >= {"|", "/", "-"}
    assert all(len(part) < 20 for part in drawn if "Waiting" in part)
    assert "\r\x1b[Kloading\r\n" in shown  # on a line of its own
    assert shown.endswith("\r\x1b[Kdone\r\n")


def test_nothing_turns_in_a_file():
    ran = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True)
    assert (ran.stdout, ran.stderr) == ("loading\ndone\n", "")
