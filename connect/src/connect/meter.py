"""Counts what a model that charges by the token costs, and stops at a limit.

While an agent runs, its requests go through here on their way to the backend: a server that only this
computer can reach. It adds up the tokens that each answer says it used, and once a session has cost its
limit, it refuses the next request. The answer that goes over is finished, so it can go over by one. The
agent never gets the backend's own key, so it can't go around this.
"""

import contextlib
import json
import secrets
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from connect.catalog import Connection


class Meter:
    def __init__(self, connection: Connection, limit: float) -> None:
        self.connection = connection
        self.limit = limit
        self.spent = 0.0
        self.key = secrets.token_urlsafe()
        self._lock = threading.Lock()

    @property
    def is_over(self) -> bool:
        return self.spent >= self.limit

    @property
    def refusal(self) -> str:
        return (
            f"stopped by ai: this session has cost ${self.spent:.2f}, and the limit for"
            f" {self.connection.model} is ${self.limit:.2f}. To carry on, start again with a higher one:"
            " --max-cost <dollars>"
        )

    def count(self, usage: dict[str, Any] | None, sent: int, received: int) -> None:
        """Add an answer's tokens. One that was cut off doesn't say, so that's guessed from its size."""
        price = self.connection.price
        if usage:
            details = usage.get("prompt_tokens_details") or {}
            reused, kept = details.get("cached_tokens") or 0, details.get("cache_write_tokens") or 0
            cost = (usage.get("prompt_tokens", 0) - reused - kept) * price["input"]
            cost += reused * price.get("cache_read", price["input"])
            cost += kept * price.get("cache_write", price["input"])
            cost += usage.get("completion_tokens", 0) * price["output"]
        else:
            cost = sent / 3 * price["input"] + received / 3 * price["output"]
        with self._lock:
            self.spent += cost / 1e6


@contextlib.contextmanager
def metered(connection: Connection, limit: float | None = None) -> Iterator[tuple[Connection, Meter | None]]:
    """The connection to use instead, and its meter, for as long as this is open. One that's free stays
    as it is."""
    if not connection.price:
        yield connection, None
        return
    meter = Meter(connection, connection.limit if limit is None else limit)
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("Counted", (_Handler,), {"meter": meter}))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield replace(connection, base_url=f"http://127.0.0.1:{server.server_port}", api_key=meter.key), meter
    finally:
        server.shutdown()
        server.server_close()


class _Handler(BaseHTTPRequestHandler):
    meter: Meter

    def do_GET(self) -> None:
        self._pass_on(None)

    def do_POST(self) -> None:
        self._pass_on(self.rfile.read(int(self.headers.get("Content-Length", 0))))

    def _pass_on(self, body: bytes | None) -> None:
        meter = self.meter
        if not secrets.compare_digest(self.headers.get("Authorization", ""), f"Bearer {meter.key}"):
            return self._refuse(401, "wrong key")
        if body is not None:
            # Only this kind of request says what it used in a way that can be counted.
            if self.path != "/chat/completions":
                return self._refuse(404, f"{self.path} isn't available through ai's cost limit")
            if meter.is_over:
                return self._refuse(402, meter.refusal)
            try:
                asked = json.loads(body)
            except ValueError:
                return self._refuse(400, "that isn't JSON")
            if asked.get("stream"):  # it only says what it used if it's asked to
                asked["stream_options"] = (asked.get("stream_options") or {}) | {"include_usage": True}
                body = json.dumps(asked).encode()
        headers = {"Authorization": f"Bearer {meter.connection.api_key}", "Content-Type": "application/json"}
        request = urllib.request.Request(f"{meter.connection.base_url}{self.path}", body, headers)
        try:
            answer = urllib.request.urlopen(request, timeout=900)
        except urllib.error.HTTPError as error:
            answer = error  # it's passed on as it is, and isn't charged for
        except OSError as error:
            return self._refuse(502, f"can't reach {meter.connection.backend}: {error}")
        with answer:
            charged = body is not None and answer.status == 200
            usage, received = None, 0
            try:
                self.send_response(answer.status)
                self.send_header("Content-Type", answer.headers.get("Content-Type", "application/json"))
                self.end_headers()
                for line in answer:  # an answer in pieces has one on each line, and any other is one line
                    received += len(line)
                    usage = _usage(line) or usage
                    self.wfile.write(line)
            finally:  # even if the agent left halfway
                if charged:
                    meter.count(usage, len(body or b""), received)

    def _refuse(self, status: int, message: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"error": {"message": message, "code": status}}).encode())

    def log_message(self, *_: object) -> None:
        pass


def _usage(line: bytes) -> dict[str, Any] | None:
    if b'"usage"' not in line:
        return None
    try:
        return json.loads(line.removeprefix(b"data:")).get("usage")
    except ValueError, AttributeError:
        return None
