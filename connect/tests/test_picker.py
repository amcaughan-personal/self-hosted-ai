"""The menu's lists, in terminals of any size."""

import fcntl
import os
import pty
import re
import select
import struct
import sys
import termios
import time

import pytest

from connect.picker import draw, fit

ROWS = [
    ("kimi", "bedrock", "$4.40 in, $22.00 out/mil", "ready now", "the most capable"),
    ("gpt-oss", "this computer", "", "free, slow", "small and weak: for testing"),
    ("qwen4", "rented (AWS)", "$2.24 an hour", "5-20 min", "the best at code of those we run ourselves"),
]


def plain(lines):
    return [re.sub(r"\x1b\[[0-9;]*m", "", line) for line in lines]


@pytest.mark.parametrize("width", [*range(5, 140), 300])
@pytest.mark.parametrize("height", [1, 3, 8, 40])
def test_it_always_fits_and_loses_nothing(width, height):
    for at, row in enumerate(ROWS):
        lines = plain(draw("Which model?", ROWS, at, width, height))
        assert len(lines) <= height
        assert all(len(line) < max(width, 10) for line in lines)
        [chosen] = [line for line in lines if line.startswith("> ")]
        assert chosen[2:6] == row[0][:4]
        if height == 40 and width > 20:
            words = " ".join(" ".join(lines).split())
            assert all(" ".join(text.split()) in words for text in row)


def test_columns_are_left_out_from_the_last():
    assert fit(ROWS, 150)[0][0].endswith("ready now   the most capable")
    assert fit(ROWS, 150)[1] == ["", "", ""]
    shown, hidden = fit(ROWS, 85)
    assert re.search(r"5-20 min +the best at[ a-z]*…$", shown[2])
    assert hidden == ["", "small and weak: for testing", "the best at code of those we run ourselves"]
    shown, hidden = fit(ROWS, 50)
    assert shown[0] == "kimi     bedrock        $4.40 in, $22.00 out/mil"
    assert hidden[0] == "ready now, the most capable"
    assert fit(ROWS, 40)[0][0] == "kimi     bedrock"  # no part of a price


def test_a_long_list_moves_with_the_choice():
    rows = [(f"row {number}",) for number in range(50)]
    lines = plain(draw("Which?", rows, 30, 80, 12))
    assert "> row 30" in lines and "  row 1" not in lines


def test_it_is_drawn_again_when_the_size_changes():
    process, terminal = pty.fork()
    if not process:
        code = f"from connect.picker import pick; print('CHOSE', pick('Which model?', {ROWS}))"
        os.execv(sys.executable, [sys.executable, "-c", code])

    def resize(width):
        fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", 24, width, 0, 0))

    def see(text):
        shown, end = "", time.time() + 10
        while text not in shown:
            assert time.time() < end, shown
            if select.select([terminal], [], [], 0.1)[0]:
                shown += os.read(terminal, 9999).decode()

    resize(120)
    see("the best at code of those we run ourselves")
    resize(45)
    see("$4.40 in, $22.00 out/mil, ready now")  # under the list
    os.write(terminal, b"\x1b[B\x1b[B\r")  # keys that arrive together are still three
    see("CHOSE 2")
    os.waitpid(process, 0)
    os.close(terminal)
