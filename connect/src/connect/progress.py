"""How `ai` marks a question, and shows that it's still working on something."""

import itertools
import os
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

DOT = "\x1b[36m•\x1b[0m" if sys.stderr.isatty() else "•"  # before each question, to tell them apart
CLEAR = "\r\x1b[K"


class Working:
    """A line that turns, with what it's waiting for and since when. Nothing is shown in a file or a pipe."""

    def __init__(self, what: str) -> None:
        self.what, self._began = what, time.monotonic()
        self._lock, self._done = threading.Lock(), threading.Event()
        self._thread = threading.Thread(target=self._turn, daemon=True)
        if sys.stderr.isatty():
            self._thread.start()

    def say(self, text: str) -> None:
        """Print a line that stays, above this one."""
        with self._lock:
            if self._thread.is_alive():
                print(CLEAR, end="", file=sys.stderr, flush=True)
            print(text, flush=True)

    def stop(self) -> None:
        self._done.set()
        if self._thread.is_alive():
            self._thread.join()

    def _turn(self) -> None:
        for mark in itertools.cycle("|/-\\"):
            seconds = int(time.monotonic() - self._began)
            line = f"{mark} {self.what}, {seconds // 60}:{seconds % 60:02}"
            with self._lock:
                # Never wider than the terminal: a line that wraps can't be cleared.
                print(CLEAR + line[: max(_width() - 1, 1)], end="", file=sys.stderr, flush=True)
            if self._done.wait(0.15):
                break
        print(CLEAR, end="", file=sys.stderr, flush=True)


@contextmanager
def working(what: str) -> Iterator[Working]:
    line = Working(what)
    try:
        yield line
    finally:
        line.stop()


def _width() -> int:
    try:
        return os.get_terminal_size(sys.stderr.fileno()).columns or 80
    except OSError:
        return 80
