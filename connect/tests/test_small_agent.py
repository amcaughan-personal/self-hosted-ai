"""The small agent, by itself: only its file, a Python, and a pretend model."""

import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from connect import small_agent


@pytest.fixture
def model():
    """Answers with each of `answers` in turn, and keeps what it was asked."""

    class Handler(BaseHTTPRequestHandler):
        answers, asked = [], []

        def do_POST(self):
            self.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            answer = self.answers.pop(0)
            self.send_response(200 if answer else 500)
            self.end_headers()
            self.wfile.write(json.dumps({"choices": [{"message": answer}]}).encode())

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Handler.url = f"http://127.0.0.1:{server.server_port}/v1"
    yield Handler
    server.shutdown()
    server.server_close()


def wants(command, **more):
    call = {"id": "1", "type": "function", "function": {"name": "run", "arguments": command}}
    return {"content": None, "tool_calls": [call], **more}


def agent(model, folder, typed, *arguments, python=sys.executable):
    alone = shutil.copy(small_agent.__file__, folder / "copied.py")
    env = os.environ | {"OPENAI_BASE_URL": model.url, "OPENAI_API_KEY": "secret", "OPENAI_MODEL": "m"}
    return subprocess.run(
        [python, "-I", alone, *arguments],
        input=typed,
        env=env,
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout


# The computer's own Python may be much older than ours.
@pytest.mark.parametrize(
    "python", {sys.executable, shutil.which("python3", path="/usr/bin") or sys.executable}
)
def test_it_runs_a_command_that_the_person_agrees_to(model, tmp_path, python):
    write = json.dumps({"command": "echo hello > new; echo key=$OPENAI_API_KEY; exit 3"})
    model.answers[:] = [wants(write, reasoning="a file"), {"content": "Done."}]
    shown = agent(model, tmp_path, "y\n", "make", "a", "file", python=python)
    assert (tmp_path / "new").read_text() == "hello\n"
    assert "echo hello > new" in shown and "Done." in shown
    _, person, thought, result = model.asked[-1]["messages"]
    assert person["content"] == "make a file" and thought["reasoning"] == "a file"
    assert result["content"] == "key=\n\nexit code 3" and result["tool_call_id"] == "1"
    model.asked.clear()


@pytest.mark.parametrize("said", ["n\n", "\n", "", "only look\n"])
def test_nothing_runs_without_a_yes(model, tmp_path, said):
    model.answers[:] = [wants('{"command": "touch new"}'), {"content": "All right."}]
    agent(model, tmp_path, said, "make a file")
    assert not (tmp_path / "new").exists()
    assert said.strip() in model.asked[-1]["messages"][-1]["content"]
    model.asked.clear()


def test_a_mistake_or_a_failure_does_not_end_it(model, tmp_path):
    model.answers[:] = [wants("{oops"), None, {"content": "Here again."}]
    shown = agent(model, tmp_path, "still there?\n", "hi")
    assert "that isn't a command" in model.asked[1]["messages"][-1]["content"]
    assert "didn't answer: 500" in shown and "Here again." in shown
    model.asked.clear()


def test_a_command_cannot_hide_from_the_person():
    assert small_agent.plain("rm x\r\x1b[2Kls\n") == "rm x\\x0d\\x1b[2Kls\n"
