"""Renting from Runpod, against a pretend one: none may be left without a deadline, or cost more than was
agreed. The start script itself (servers/pod-boot.sh) needs a real container."""

import base64
import io
import json
import signal
import subprocess
import tarfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from connect import runpod, training
from connect.catalog import load_catalog
from connect.rented import RentError
from connect.serving import serving

REPO = Path(__file__).parents[2]
CATALOG = load_catalog(REPO)
MODEL = "qwen3.8-27b"


class Pretend(ThreadingHTTPServer):
    """Runpod's API. `refuse` says how to answer the next requests of a kind instead."""

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Answer)
        self.pods, self.asked, self.refuse, self.cost, self.made = {}, [], {}, 1.09, {}


class Answer(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def answer(self):
        here, body = self.server, self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body, (_, *rest) = json.loads(body or b"{}"), self.path.strip("/").split("/")
        here.asked.append((self.command, self.path, body))
        if refusals := here.refuse.get(self.command):
            status = refusals.pop(0)
            if status:
                return self.say(status, {"detail": "no such thing", "status": status, "title": "x"})
        if rest:
            if not (pod := here.pods.get(rest[0])):
                return self.say(404, {"detail": "pod not found"})
            if rest[1:]:
                return self.say(200, {"exitCode": 0, "stderr": "", "stdout": "ssh-ed25519 THEIRS root@x\n"})
            if self.command == "PATCH":
                pod.update(body)
            if self.command == "DELETE":
                del here.pods[rest[0]]
            return self.say(200, pod)
        if self.command == "GET":
            return self.say(200, {"pods": list(here.pods.values())})
        once = self.headers["Idempotency-Key"]
        pod = here.made.setdefault(once, f"pod{len(here.made)}")
        given = {key: body[key] for key in ("name", "gpu", "env", "stopAt")}
        about = {"id": pod, "status": "RUNNING", "cost": here.cost, "createdAt": "2026-12-01T00:00:00Z"}
        here.pods[pod] = given | about | {"ssh": {"direct": {"host": "1.2.3.4", "port": 5}}}
        if here.refuse.get("lost", []):  # it was made, but the answer didn't arrive
            here.refuse["lost"].pop()
            return self.say(502, {})
        self.say(201, here.pods[pod])

    do_GET = do_POST = do_PATCH = do_DELETE = answer

    def say(self, status, body):
        content = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


@pytest.fixture
def api(monkeypatch):
    server = Pretend()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("RUNPOD_API_URL", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("RUNPOD_API_KEY", "pretend")
    monkeypatch.setattr(time, "sleep", lambda _: None)
    yield server
    server.shutdown()


@pytest.fixture
def rent(api, monkeypatch):
    place = runpod.Runpod()
    monkeypatch.setattr(place, "_attach", lambda *_: None)
    # Renting changes what these do, and here that's for every test after this, and what those start.
    before = {each: signal.getsignal(each) for each in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)}
    yield lambda model=MODEL, **more: place.begin(CATALOG, model, **more)
    for each, handler in before.items():
        signal.signal(each, handler)


def hours_left(pod):
    return (datetime.fromisoformat(pod["stopAt"]).timestamp() - time.time()) / 3600


def created(api):
    return [body for method, path, body in api.asked if (method, path) == ("POST", "/pods")]


def test_it_has_a_deadline_from_the_start_and_then_its_own(api, rent):
    rent(hours=2)
    [pod] = api.pods.values()
    assert hours_left(created(api)[0]) == pytest.approx(runpod.LAST_RESORT, abs=0.05)
    assert hours_left(pod) == pytest.approx(2, abs=0.05)
    assert created(api)[0]["restarts"] == {"policy": "NEVER", "terminateOnExit": True}
    assert created(api)[0]["ports"] == ["22/tcp"]  # the model's own isn't open


def test_one_whose_deadline_cant_be_set_is_deleted(api, rent):
    api.refuse["PATCH"] = [500]
    with pytest.raises(RentError):
        rent()
    assert not api.pods


def test_one_that_costs_more_than_was_agreed_is_deleted(api, rent):
    api.cost = 1.49
    with pytest.raises(RentError, match=r"now wants \$1.49 an hour, not \$1.09"):
        rent()
    assert not api.pods


def test_a_lost_answer_doesnt_rent_two(api, rent):
    api.refuse["lost"] = [1]
    rent()
    assert len(created(api)) == 2 and len(api.pods) == 1


def test_one_that_was_made_without_an_answer_is_deleted(api, rent):
    api.refuse["lost"] = [1] * 4
    with pytest.raises(RentError):
        rent()
    assert not api.pods


def test_another_gpu_is_tried_only_if_its_no_dearer(api, rent):
    api.refuse["POST"] = [400]
    rent()
    assert [body["gpu"]["id"] for body in created(api)] == ["NVIDIA L40S", "NVIDIA RTX 6000 Ada Generation"]
    api.pods.clear(), api.asked.clear()
    api.refuse["POST"] = [400]
    with pytest.raises(RentError, match="no free NVIDIA L4 right now"):
        rent("gpt-oss-20b")
    assert len(created(api)) == 1


def test_no_credit_is_said_at_once(api, rent):
    api.refuse["POST"] = [402]
    with pytest.raises(RentError, match="no such thing"):
        rent()
    assert len(created(api)) == 1


def test_one_that_stopped_isnt_running_and_is_cleared_away(api, rent):
    rent()
    api.pods["pod0"]["status"] = "EXITED"
    api.pods["theirs"] = api.pods["pod0"] | {"id": "theirs", "name": "something else"}
    assert runpod.Runpod().machines() == []
    rent()
    assert set(api.pods) == {"theirs", "pod1"}


def test_it_says_what_its_doing_even_before_the_container_starts(api, rent):
    rent()
    [machine] = runpod.Runpod().machines()
    api.refuse["POST"] = [409, 503]
    assert [runpod.Runpod().stage(machine) for _ in range(2)] == ["getting the server", ""]


def test_without_a_key_nothing_is_asked_unless_one_was_rented(api, rent, monkeypatch):
    rent()
    monkeypatch.delenv("RUNPOD_API_KEY")
    with pytest.raises(RentError, match="one was rented, but there's no key"):
        runpod.Runpod().machines()
    runpod.Runpod().background.forget()
    assert runpod.Runpod().machines() == []
    with pytest.raises(RentError, match="Make a key"):
        rent()
    saved = Path.home() / ".runpod/config.toml"
    saved.parent.mkdir(parents=True)
    saved.write_text('apikey = "pretend"')
    assert len(runpod.Runpod().machines()) == 1


def test_the_connection_checks_who_is_at_the_other_end(api, rent):
    rent()
    [machine] = runpod.Runpod().machines()
    command = runpod._ssh(machine, "-N")
    assert command[-3:] == ["-p", "5", "root@1.2.3.4"] and "StrictHostKeyChecking=yes" in command
    [known] = [part.split("=")[1] for part in command if part.startswith("UserKnownHostsFile=")]
    assert Path(known).read_text() == f"{machine.id} ssh-ed25519 THEIRS\n"
    sent = api.asked[-2][2]["command"][-1]
    assert sent.startswith("ssh-ed25519 ") and "PRIVATE" not in str(api.asked)


@pytest.mark.parametrize(
    "model", [m for m, entry in CATALOG["models"].items() if entry.get("run", {}).get("gpu_memory")]
)
def test_every_model_can_be_sent(model):
    catalog = training.with_trainers(CATALOG)
    for name in {model, f"{model}-train"} & catalog["models"].keys():
        image, packed = runpod._boot_files(name, serving(catalog, name))
        assert "@sha256:" in image
        assert len(packed) < 90_000  # Runpod takes 100 KB for everything
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(packed))) as tar:
            setup = tar.extractfile("setup.sh").read()
        assert subprocess.run(["bash", "-n"], input=setup, check=False).returncode == 0


def test_a_dockerfile_becomes_a_script(tmp_path):
    text = """# a comment
FROM base@sha256:1
COPY a b /to/
ENV ONE=1 TWO="a b"
RUN x \\
  && y 'z'
USER vllm
HEALTHCHECK CMD ["true"]
ENTRYPOINT ["vllm", "serve"]
CMD ["--x", \\
     "a b"]
"""
    image, script = runpod.as_script(text, "m", "a/b@c1", ["--more"])
    assert image == "base@sha256:1"
    pretend = 'mkdir() { :; }; cp() { echo "cp $*"; }; as() { echo "as $*"; }\nmain() {\n'
    said = f'{pretend}{script}}}\nmain; echo "$user $ONE $TWO"; printf "%s|" "${{server[@]}}"'
    assert subprocess.run(["bash", "-c", said], capture_output=True, text=True).stdout == (
        "cp -r /opt/ai/files/a /opt/ai/files/b /to/\nas root sh -c x   && y 'z'\nvllm 1 a b\n"
        "vllm|serve|a/b|--revision|c1|--x|a b|--more|--host|127.0.0.1|"
    )
    for line in ("ADD x /", "FROM second", "COPY --from=build /a /b", "ARG OTHER"):
        with pytest.raises(RentError, match="can't be done on Runpod"):
            runpod.as_script(f"FROM a\n{line}", "m", "a/b@c1", [])
