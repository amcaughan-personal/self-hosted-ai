"""What a paid model costs is counted, and a session stops at its limit."""

import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from folders import write

from connect.catalog import Connection
from connect.meter import metered

PRICE = {"input": 2.0, "output": 10.0, "cache_read": 1.0, "cache_write": 4.0}
# 100 plain, 200 reused and 300 kept, then 50 back: 200 + 200 + 1200 + 500 millionths of a dollar
USAGE = {
    "prompt_tokens": 600,
    "completion_tokens": 50,
    "prompt_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 300},
}
COST = 0.0021


@pytest.fixture
def api():
    """A company's API. It says what was used, but for an answer in pieces only if it's asked to."""

    class Api(BaseHTTPRequestHandler):
        seen = []

        def do_GET(self):
            self.answer(200, {"data": [{"id": "x"}]})

        def do_POST(self):
            asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.seen.append((self.path, self.headers["Authorization"], asked))
            if asked.get("fail"):
                return self.answer(429, {"error": "slow down"})
            if not asked.get("stream"):
                return self.answer(200, {"choices": ["hi"], "usage": USAGE})
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'data: {"choices": ["h"], "usage": null}\n\n')
            self.wfile.flush()
            time.sleep(asked.get("wait", 0))
            if asked.get("stream_options", {}).get("include_usage"):
                self.wfile.write(b"data: " + json.dumps({"choices": [], "usage": USAGE}).encode() + b"\n\n")
            self.wfile.write(b"data: [DONE]\n\n")

        def answer(self, status, content):
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(content).encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    Api.connection = Connection(
        "m", "api", f"http://127.0.0.1:{server.server_port}/v1", "x", 9000, "real", price=PRICE
    )
    yield Api
    server.shutdown()


def post(connection, path="/chat/completions", key=None, **body):
    headers = {"Authorization": f"Bearer {key or connection.api_key}"}
    request = urllib.request.Request(connection.base_url + path, json.dumps(body).encode(), headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def settled(meter, cost):
    for _ in range(100):
        if meter.spent == pytest.approx(cost):
            return True
        time.sleep(0.02)
    return False


def test_every_kind_of_token_is_counted_whole_or_in_pieces(api):
    with metered(api.connection) as (use, meter):
        assert json.loads(post(use)[1])["choices"] == ["hi"]
        assert settled(meter, COST)
        assert post(use, stream=True)[1].endswith("data: [DONE]\n\n")
        assert settled(meter, 2 * COST)
    path, key, asked = api.seen[-1]
    assert (path, key) == ("/v1/chat/completions", "Bearer real")
    assert asked == {"stream": True, "stream_options": {"include_usage": True}}


def test_it_stops_at_the_limit(api):
    with metered(api.connection, 1.5 * COST) as (use, meter):
        assert post(use)[0] == 200
        assert settled(meter, COST)
        assert post(use)[0] == 200  # not over yet when it was asked
        assert settled(meter, 2 * COST)
        status, said = post(use)
        assert status == 402 and "the limit for m is $0.00" in said and "--max-cost" in said
    assert len(api.seen) == 2


def test_an_answer_without_a_count_is_guessed_and_a_failed_one_is_free(api):
    with metered(api.connection) as (use, meter):
        assert post(use, fail=True)[0] == 429
        time.sleep(0.1)
        assert meter.spent == 0
        meter.count(None, 3000, 300)
        assert meter.spent == pytest.approx(0.003)


def test_nothing_goes_around_it(api):
    with metered(api.connection) as (use, _):
        assert use.api_key != "real"
        assert post(use, key="guess")[0] == 401
        assert post(use, path="/responses")[0] == 404
    assert api.seen == []


def test_a_free_model_isnt_touched(api):
    free = Connection("m", "local", "http://localhost:1", "x", 9000, "none")
    with metered(free) as (use, meter):
        assert use is free and meter is None


@pytest.mark.parametrize(("extra", "limit"), [([], "0.00"), (["--max-cost", "9"], None)])
def test_ai_says_what_a_session_cost(api, tmp_path, monkeypatch, extra, limit):
    model = {"hosted": {"api": {"id": "x", "price": PRICE, "limit": 0.001}}, "context": 9000}
    backend = {"base_url": api.connection.base_url}
    write(tmp_path, {"backends": {"api": backend}, "models": {"m": model}})
    monkeypatch.setenv("AI_CONFIG", str(tmp_path))
    ask = (
        'curl -s $OPENAI_BASE_URL/chat/completions -H "Authorization: Bearer $OPENAI_API_KEY" -d "{}"; exit 3'
    )
    done = subprocess.run(
        [shutil.which("ai"), "sh", "-c", ask, "--model", "m", *extra], capture_output=True, text=True
    )
    assert done.returncode == 3
    assert "this session cost about $0.00" in done.stderr
    assert ("stopped by ai" in done.stderr) == bool(limit)
