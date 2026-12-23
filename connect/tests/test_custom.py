"""servers/custom.py, the shared half of a server of our own, with a pretend model's half."""

import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from folders import write

from connect.catalog import load_catalog
from connect.serving import CUSTOM, serving

SERVER = """
import time
def load(model, revision):
    return f"{model} at {revision}"
def make(loaded, request):
    if "input" not in request:
        raise ValueError("no input")
    time.sleep(request.get("wait", 0))
    return f"{loaded}: {request['input'] + ''}".encode()
"""


@pytest.fixture
def ask(tmp_path):
    shutil.copy(CUSTOM, tmp_path)
    (tmp_path / "server.py").write_text(SERVER)
    with socket.socket() as free:
        free.bind(("localhost", 0))
        port = free.getsockname()[1]
    names = ["--served-model-name", "tune", "tune:small"]
    command = [sys.executable, tmp_path / "custom.py", "a/b", "--revision", "c1", *names, "--port", str(port)]
    process = subprocess.Popen(command, stderr=subprocess.DEVNULL)

    def ask(path, body=None):
        data = None if body is None else json.dumps(body).encode()
        try:
            with urllib.request.urlopen(f"http://localhost:{port}{path}", data, timeout=10) as answer:
                return answer.status, answer.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, error.read().decode()

    for _ in range(100):
        try:
            assert ask("/health")[0] == 200
            break
        except OSError:
            time.sleep(0.05)
    yield ask
    process.kill()
    process.wait()


def test_it_answers_like_any_other_server(ask):
    assert json.loads(ask("/v1/models")[1])["data"] == [{"id": "tune"}, {"id": "tune:small"}]
    assert ask("/v1/audio/speech", {"input": "jazz"}) == (200, "a/b at c1: jazz")
    assert ask("/v1/audio/speech", {}) == (400, '{"error": "no input"}')
    status, why = ask("/v1/audio/speech", {"input": 5})
    assert (status, "TypeError" in why) == (500, True)
    assert ask("/health")[0] == 200  # a failure doesn't end it


def test_its_numbers_say_whether_its_working(ask):
    slow = threading.Thread(target=ask, args=("/v1/audio/speech", {"input": "x", "wait": 0.5}))
    slow.start()
    time.sleep(0.2)
    assert "custom:num_requests_running{} 1\n" in ask("/metrics")[1]
    slow.join()
    numbers = ask("/metrics")[1]
    assert "custom:num_requests_running{} 0\n" in numbers
    assert "custom:requests_success_total{} 1\n" in numbers


def test_the_shared_half_is_added_only_to_a_server_of_our_own(tmp_path):
    model = {"source": "a/b@c1", "serve": {"gpu_memory": 1}}
    write(tmp_path, {"models": {"m": model}})
    folder = tmp_path / "models/m"
    (folder / "Dockerfile").write_text("FROM x")

    def files():
        [line] = [x for x in serving(load_catalog(tmp_path), "m").splitlines() if x.startswith("files=")]
        unpack = "base64 -d | tar -tz"
        names = subprocess.run(unpack, shell=True, input=line[6:].encode(), capture_output=True, check=True)
        return names.stdout.decode().split()

    assert files() == ["Dockerfile"]
    (folder / "server.py").write_text(SERVER)
    assert files() == ["Dockerfile", "custom.py", "server.py"]


def test_every_server_of_our_own_can_be_read():
    for file in Path(CUSTOM).parents[1].glob("models/*/server.py"):
        source = file.read_text()
        compile(source, str(file), "exec")
        assert "def load(" in source and "def make(" in source
