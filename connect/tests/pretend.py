"""A pretend model server: it takes a while to load, then answers at once with tiny files."""

import base64
import io
import json
import threading
import wave
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

MP4 = b"\0\0\0\x10ftypisom\0\0\0\0"


class Server:
    """`model` says what's on its machine, if there is one. Each loads for the first `loading` looks."""

    def __init__(self, model: Callable[[], str | None], loading: int = 3) -> None:
        self.model, self.loading = model, loading
        self.looks: dict[str, int] = {}
        self.asked: list[tuple[str, str, str]] = []  # the model, the path and what was sent
        self.fail = False  # the next video
        self.busy = False  # according to its metrics
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self._answer(server.get(self.path))

            def do_POST(self) -> None:
                sent = self.rfile.read(int(self.headers["Content-Length"])).decode(errors="replace")
                server.asked.append((server.model() or "", self.path.removeprefix("/v1"), sent))
                self._answer(server.post(self.path))

            def _answer(self, content: bytes | dict[str, object]) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(content if isinstance(content, bytes) else json.dumps(content).encode())

            def log_message(self, *_: object) -> None:
                pass

        self._http = ThreadingHTTPServer(("localhost", 0), Handler)
        self.address = f"http://localhost:{self._http.server_port}/v1"
        threading.Thread(target=self._http.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._http.shutdown()

    def get(self, path: str) -> bytes | dict[str, object]:
        if path.endswith("/models"):
            model = self.model()
            if not model:
                return {"data": []}
            self.looks[model] = self.looks.get(model, 0) + 1
            return {"data": [{"id": model}] if self.looks[model] > self.loading else []}
        if path == "/metrics":
            return b'vllm:num_requests_running{engine="0"} %d.0\n' % self.busy
        if path.endswith("/content"):
            return MP4
        status, self.fail = "failed" if self.fail else "completed", False
        return {"id": "v1", "status": status, "error": "it ran out of memory"}

    def post(self, path: str) -> bytes | dict[str, object]:
        content = io.BytesIO()
        if path.endswith("/videos"):
            return {"id": "v1", "status": "queued"}
        if path.endswith("/speech"):
            with wave.open(content, "wb") as sound:
                sound.setparams((1, 2, 8000, 0, "NONE", ""))
                sound.writeframes(b"\0" * 16000)
            return content.getvalue()
        Image.new("RGB", (8, 8)).save(content, "PNG")
        return {"data": [{"b64_json": base64.b64encode(content.getvalue()).decode()}]}
