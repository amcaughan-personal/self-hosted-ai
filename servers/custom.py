"""The shared half of a server that we write ourselves, for a model that vLLM can't run.

A model's own half is server.py in its folder, with two functions:

    load(model, revision)    gets it ready, from a folder or Hugging Face, and returns whatever make needs
    make(loaded, request)    the finished file, as bytes, for one request: a dict with what `ai` sent.
                             A ValueError is for a request that can't work, and its text is the reason

If that takes so long that the connection could break, it can also have:

    look(name)               a file that it has made so far, or None if there's no such file. Without a name,
                             a dict that says how far it has got. `ai train` needs its `step`, and its
                             `files`, with their sizes. This adds the request's `id`, and its `state`:
                             working, done or failed. They're at /v1/made/<name>

This adds what gpu.sh, `ai` and stop-when-idle.sh expect of any server. gpu.sh starts it as it does vLLM:
<model> [--revision <commit>] --served-model-name <name>. `ai serving` adds this file to the folder.
"""

import argparse
import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import server


class Handler(BaseHTTPRequestHandler):
    names = ()
    loaded = None
    one_at_a_time = threading.Lock()
    counting = threading.Lock()
    unfinished = finished = 0
    last = {}  # the latest request, for look

    def do_GET(self):
        if self.path == "/health":
            self.answer(200, b"")
        elif self.path == "/v1/models":
            self.answer(200, {"data": [{"id": name} for name in self.names]})
        elif self.path == "/metrics":  # stop-when-idle.sh deletes a machine whose numbers stay the same
            lines = f"custom:num_requests_running{{}} {self.unfinished}\n"
            lines += f"custom:requests_success_total{{}} {self.finished}\n"
            self.answer(200, lines.encode())
        elif self.path.startswith("/v1/made/") and hasattr(server, "look"):
            last = dict(self.last)  # before looking, so that `done` is never sent without the last files
            name = self.path.removeprefix("/v1/made/")
            found = server.look(name)
            self.answer(404 if found is None else 200, (found or b"") if name else found | last)
        else:
            self.answer(404, {"error": f"nothing is at {self.path}"})

    def do_POST(self):
        self.count(unfinished=1)
        try:
            request = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            made = self.make(request)
            self.count(finished=1)
            self.answer(200, made)
        except ValueError as error:
            self.answer(400, {"error": str(error)})
        except ConnectionError:
            pass  # whoever asked has gone
        except Exception as error:
            traceback.print_exc()
            self.answer(500, {"error": f"{type(error).__name__}: {error}"})
        finally:
            self.count(unfinished=-1)

    def make(self, request):
        with self.one_at_a_time:
            Handler.last = {"id": request.get("id"), "state": "working"}
            try:
                made = server.make(self.loaded, request)
            except Exception as error:
                Handler.last = self.last | {"state": "failed", "why": f"{error}"}
                raise
            Handler.last = self.last | {"state": "done"}
            return made

    def count(self, unfinished=0, finished=0):
        with self.counting:
            Handler.unfinished += unfinished
            Handler.finished += finished

    def answer(self, status, content):
        if isinstance(content, dict):
            content = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_request(self, code="-", size="-"):
        if self.command == "POST":  # not each look at its health
            super().log_request(code, size)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("model")
    parser.add_argument("--revision")
    parser.add_argument("--served-model-name", nargs="+", required=True)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    Handler.names = args.served_model_name
    Handler.loaded = server.load(args.model, args.revision)
    ThreadingHTTPServer(("", args.port), Handler).serve_forever()  # it answers only once it's ready
