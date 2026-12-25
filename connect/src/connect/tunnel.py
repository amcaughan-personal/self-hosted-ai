"""Makes a rented machine's port 8000 a port here, reopening it as needed: sessions close after a while
without traffic, and can't open until the machine has started. For every place that rents machines."""

import contextlib
import os
import signal
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable

from connect.rented import DELETED, Machine, RentError

OPENED = "Waiting for connections"  # what AWS's command says


class Tunnel:
    """`session` is the command that opens it, which prints OPENED once it has. It may raise a RentError if
    it's too early for one. `machines` lists what's rented, to see when this one is gone."""

    def __init__(
        self, machine: Machine, machines: Callable[[], list[Machine]], session: Callable[[], list[str]]
    ) -> None:
        self.machine = machine
        self.machines = machines
        self.session = session
        self.ended = ""
        self._closing = threading.Event()
        self._session: subprocess.Popen[bytes] | None = None
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._keep_open, daemon=True)
        self._thread.start()

    def close(self) -> None:
        with self._lock:  # so that no session starts after this
            self._closing.set()
            self._stop_session()
        self._thread.join(timeout=3)

    def _keep_open(self) -> None:
        while not self._closing.is_set():
            self._open_once()
            if self._closing.wait(0):
                return
            try:
                deleted = self._is_deleted()
            except RentError as error:
                self.ended = f"lost touch with it: {error}"
                return
            if deleted:
                self.ended = DELETED
                return

    def _is_listed(self) -> bool:
        return self.machine.id in (machine.id for machine in self.machines())

    def _is_deleted(self) -> bool:
        """The provider's list can miss a running machine for a moment, so it takes a few looks to be sure."""
        for _ in range(4):
            time.sleep(5)
            if self._is_listed():
                return False
        return True

    def _open_once(self) -> None:
        try:
            command = self.session()
        except RentError:
            return
        with tempfile.TemporaryFile() as log:
            with self._lock:
                if self._closing.is_set():
                    return
                # Its own process group, so that stopping it also stops what it started.
                self._session = session = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            # One opened too early can hang without an error, so each gets 20 seconds to open.
            opened = False
            for _ in range(20):
                time.sleep(1)
                opened = OPENED.encode() in os.pread(log.fileno(), 100_000, 0)
                if opened or session.poll() is not None:
                    break
            if opened:
                self._watch(session)
            else:
                self._stop_session()
            session.wait()

    def _watch(self, session: subprocess.Popen[bytes]) -> None:
        """Until it ends. It doesn't notice when the machine is deleted, so ask every minute."""
        seconds = 0
        while session.poll() is None:
            time.sleep(1)
            seconds += 1
            if seconds % 60 == 0:
                with contextlib.suppress(RentError):  # the tunnel can still be working
                    if not self._is_listed() and self._is_deleted():
                        self._stop_session()
                        return

    def _stop_session(self) -> None:
        if self._session and self._session.poll() is None:
            os.killpg(self._session.pid, signal.SIGTERM)
