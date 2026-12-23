"""A connection that stays open when the terminal is closed, and what this computer remembers about the
machine at its other end. So `ai` can say what's up, and what it costs, without asking the provider."""

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any


def _folder() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "self-hosted-ai"


class Background:
    """For one place. The process that has the connection open keeps a lock for as long as it lives, so
    one that crashed is never taken for one that works."""

    def __init__(self, name: str) -> None:
        self.name = name

    # --- For the process that has it open

    @contextmanager
    def held(self) -> Iterator[bool]:
        """False if another process has it already."""
        path = self._path("lock")
        with path.open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            lock.truncate(0)
            lock.write(str(os.getpid()))
            lock.flush()
            yield True

    # --- For everything else

    def is_open(self) -> bool:
        path = self._path("lock")
        if not path.exists():
            return False
        with path.open() as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False

    def open(self) -> None:
        """Start `ai <place> hold` by itself, unless there is one."""
        if self.is_open():
            return
        with self._path("log").open("w") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "connect", self.name, "hold"],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,  # Ctrl-C and a closed terminal don't reach it
            )
        while process.poll() is None and not self.is_open():
            time.sleep(0.1)

    def close(self) -> None:
        if self.is_open():
            os.kill(int(self._path("lock").read_text()), signal.SIGTERM)
            for _ in range(100):
                if not self.is_open():
                    return
                time.sleep(0.1)

    @property
    def ended(self) -> str:
        """Why it stopped, or nothing while it's open."""
        if self.is_open():
            return ""
        said = self._path("log").read_text().strip().splitlines() if self._path("log").exists() else []
        return said[-1] if said else "the connection stopped"

    # --- What's at its other end

    def note(self, **about: Any) -> None:
        part = self._path(f"{os.getpid()}.part")
        part.write_text(json.dumps(self.noted() | about))
        part.rename(self._path("json"))

    def noted(self) -> dict[str, Any]:
        try:
            return json.loads(self._path("json").read_text())
        except OSError, ValueError:
            return {}

    def forget(self) -> None:
        self._path("json").unlink(missing_ok=True)

    def _path(self, kind: str) -> Path:
        _folder().mkdir(parents=True, exist_ok=True)
        return _folder() / f"{self.name}.{kind}"
