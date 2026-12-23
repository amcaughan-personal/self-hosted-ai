"""`ai gpu` and servers/models.sh against a fake `aws`: no rented machine may be left without a deadline."""

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).parents[2]
MODELS_SH = REPO / "servers" / "models.sh"
AI = shutil.which("ai")

# Keeps the machine and its timer as files, and logs each call. FAIL names an action that fails.
FAKE_AWS = """#!/usr/bin/env bash
echo "$1 $2" >>"$STATE/calls"
arg() { while [ $# -gt 1 ]; do [ "$1" = "$name" ] && echo "$2"; shift; done; }
if [ "$2" = "${FAIL:-}" ]; then echo "${ERROR:-AccessDenied}" >&2; exit 1; fi
case "$2" in
  describe-instances) # it was started half an hour ago
    if [ -f "$STATE/machine" ]; then echo "$(cat "$STATE/machine") $(date -Iseconds -d '-30 min')"; fi ;;
  describe-subnets) printf 'subnet-a\\tsubnet-b\\n' ;;
  run-instances) name=--user-data arg "$@" >"$STATE/user-data"; name=--instance-type arg "$@" >"$STATE/type"
    echo "i-0abc g6e.xlarge qwen3.8-27b" >"$STATE/machine"; echo i-0abc ;;
  terminate-instances) rm "$STATE/machine" ;;
  get-caller-identity) echo 123456789012 ;;
  list-schedules) [ ! -f "$STATE/timer" ] || echo self-hosted-ai-gpu-stop ;;
  get-schedule) cat "$STATE/timer" ;;
  create-schedule | update-schedule)
    name=--target arg "$@" >"$STATE/target"
    printf '%s\\t%s\\n' "$(name=--schedule-expression arg "$@")" "$(cat "$STATE/target")" >"$STATE/timer" ;;
  delete-schedule) rm "$STATE/timer" ;;
  get-console-output) cat "$STATE/console" 2>/dev/null || true ;;
  start-session)
    if [ -f "$STATE/console" ]; then echo "Waiting for connections"; exec /bin/sleep 60; fi
    if [ -f "$STATE/hang" ]; then rm "$STATE/hang"; exec /bin/sleep 60; fi
    rm -f "$STATE/machine" ;; # so that `connect` ends
esac
"""


@pytest.fixture
def gpu(tmp_path):
    for name, content in {
        "aws": FAKE_AWS,
        "session-manager-plugin": "#!/bin/sh\n",
        "opencode": '#!/bin/sh\necho "opencode $* on $OPENAI_MODEL"\n',
    }.items():
        (tmp_path / name).write_text(content)
        (tmp_path / name).chmod(0o755)

    # Python reads this file when it starts: waiting takes no time in these tests.
    (tmp_path / "sitecustomize.py").write_text(
        "import time\nreal = time.sleep\ntime.sleep = lambda seconds: real(min(seconds, 0.05))\n"
    )
    catalog = yaml.safe_load((REPO / "models.yaml").read_text())
    catalog["backends"]["gpu"]["base_url"] = "http://localhost:1/v1"  # nothing answers there
    (tmp_path / "models.yaml").write_text(yaml.safe_dump(catalog))

    def run(*args, script=(AI, "gpu"), **env):
        return subprocess.run(
            [*script, *args],
            env=environment(tmp_path) | env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    return run


def environment(tmp_path):
    return os.environ | {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "PYTHONPATH": str(tmp_path),
        "MODELS_FILE": str(tmp_path / "models.yaml"),
        "STATE": str(tmp_path),
    }


def running(tmp_path):
    (tmp_path / "machine").write_text("i-0abc g6.xlarge gpt-oss-20b\n")


def calls(tmp_path):
    return (tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else ""


def hours_left(tmp_path):
    expression = (tmp_path / "timer").read_text().split("\t")[0]
    deadline = datetime.strptime(expression, "at(%Y-%m-%dT%H:%M:%S)").replace(tzinfo=UTC)
    return (deadline.timestamp() - time.time()) / 3600


def test_up_sets_a_deadline_for_that_machine(gpu, tmp_path):
    result = gpu("up", "qwen3.8-27b", "--hours", "2")
    assert "at most $3.72 for 2 h" in result.stdout
    assert hours_left(tmp_path) == pytest.approx(2, abs=0.05)
    target = json.loads((tmp_path / "target").read_text())
    assert json.loads(target["Input"]) == {"InstanceIds": ["i-0abc"]}
    assert target["RoleArn"] == "arn:aws:iam::123456789012:role/self-hosted-ai-gpu-stop"


@pytest.mark.parametrize("action", ["create-schedule", "list-schedules"])
def test_a_machine_whose_deadline_cant_be_set_is_deleted(gpu, tmp_path, action):
    assert gpu("up", "qwen3.8-27b", FAIL=action).returncode != 0
    assert "ec2 terminate-instances" in calls(tmp_path)
    assert not (tmp_path / "machine").exists()


def test_up_tries_each_data_centre_only_when_one_is_full(gpu, tmp_path):
    result = gpu("up", "qwen3.8-27b", FAIL="run-instances", ERROR="InsufficientInstanceCapacity")
    assert "no free g6e.xlarge" in result.stderr
    assert calls(tmp_path).count("run-instances") == 2
    gpu("up", "qwen3.8-27b", FAIL="run-instances")
    assert calls(tmp_path).count("run-instances") == 3


def test_up_waits_for_the_last_machine_to_be_deleted(gpu, tmp_path):
    result = gpu("up", "qwen3.8-27b", FAIL="run-instances", ERROR="VcpuLimitExceeded")
    assert result.stdout.count("Waiting for AWS to finish deleting") == 1
    assert calls(tmp_path).count("run-instances") == 21


def test_only_one_machine_at_a_time(gpu, tmp_path):
    running(tmp_path)
    assert "already running" in gpu("up", "qwen3.8-27b").stderr
    assert "run-instances" not in calls(tmp_path)
    assert (tmp_path / "machine").exists()


def test_extend_adds_to_the_deadline(gpu, tmp_path):
    running(tmp_path)
    gpu("extend", "2")
    assert "at most $2.40 more" in gpu("extend", "3").stdout
    assert hours_left(tmp_path) == pytest.approx(5, abs=0.05)
    assert "more than 12 hours" in gpu("extend", "8").stderr
    assert hours_left(tmp_path) == pytest.approx(5, abs=0.05)


def test_an_earlier_machines_timer_doesnt_count(gpu, tmp_path):
    running(tmp_path)
    gpu("extend", "9")
    (tmp_path / "machine").write_text("i-0def g6.xlarge gpt-oss-20b\n")
    assert "WITHOUT a deadline" in gpu("status").stderr
    gpu("extend", "1")
    assert hours_left(tmp_path) == pytest.approx(1, abs=0.05)
    status = gpu("status").stdout
    assert "is running gpt-oss-20b until" in status
    assert "So far: 30 min, about $0.40, at $0.80 an hour" in status
    assert "Not connected from here" in status


@pytest.fixture
def server(gpu, tmp_path):
    """A model server at the gpu backend's address."""

    class Models(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"data": [{"id":"qwen3.8-27b"}]}')

        def log_message(self, *_):
            pass

    server = HTTPServer(("localhost", 0), Models)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    catalog = yaml.safe_load((tmp_path / "models.yaml").read_text())
    catalog["backends"]["gpu"]["base_url"] = f"http://localhost:{server.server_port}/v1"
    (tmp_path / "models.yaml").write_text(yaml.safe_dump(catalog))
    yield
    server.shutdown()


def test_up_can_start_an_agent_on_the_model(gpu, server, tmp_path):
    (tmp_path / "console").write_text("stage: loading\n")
    result = gpu("up", "qwen3.8-27b", "--hours", "1", "--", "opencode", "run", "hi", "--hours")
    assert "run hi --hours on qwen3.8-27b" in result.stdout
    assert (tmp_path / "type").read_text() == "g6e.xlarge\n"
    boot = (tmp_path / "user-data").read_text()
    assert "model=qwen3.8-27b bucket=self-hosted-ai-models-123456789012" in boot
    assert "--tool-call-parser qwen3_coder" in boot
    assert len(boot) < 16_000  # AWS's limit
    assert subprocess.run(["bash", "-n", tmp_path / "user-data"], check=False).returncode == 0
    assert (tmp_path / "machine").exists()  # closing the agent leaves it running


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_stopping_it_closes_the_tunnel_but_leaves_the_machine(gpu, server, tmp_path, stop):
    (tmp_path / "machine").write_text("i-0abc g6e.xlarge qwen3.8-27b\n")
    (tmp_path / "console").write_text("stage: model ready\n")
    process = subprocess.Popen(
        [AI, "gpu", "connect"], env=environment(tmp_path), stdout=subprocess.PIPE, text=True
    )
    said = ""
    for line in process.stdout:
        said += line
        if "Ctrl-C disconnects" in line:
            break
    assert "ai opencode --model qwen3.8-27b --on gpu" in said
    assert "http://localhost:" in said and "tunnel from this computer to i-0abc" in said
    while not (sessions := tunnels(tmp_path)):
        time.sleep(0.05)
    process.send_signal(stop)
    assert "still running" in process.communicate(timeout=10)[0]
    assert sessions and not tunnels(tmp_path)
    assert (tmp_path / "machine").exists()


def tunnels(tmp_path):
    """Running tunnels of this test: processes with its STATE that are its fake session."""
    found = []
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            session = (folder / "cmdline").read_bytes() == b"/bin/sleep\x0060\x00"
            if session and f"STATE={tmp_path}\0".encode() in (folder / "environ").read_bytes():
                found.append(folder.name)
        except OSError:
            pass
    return found


@pytest.mark.parametrize("stop", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_stopping_it_before_the_deadline_is_set_deletes_the_machine(gpu, tmp_path, stop):
    aws = (tmp_path / "aws").read_text()
    (tmp_path / "aws").write_text(aws.replace("  list-schedules)", "  list-schedules) /bin/sleep 2;"))
    process = subprocess.Popen([AI, "gpu", "up", "qwen3.8-27b"], env=environment(tmp_path))
    while not (tmp_path / "machine").exists() or "list-schedules" not in calls(tmp_path):
        time.sleep(0.05)
    process.send_signal(stop)
    assert process.wait(timeout=10) != 0
    assert not (tmp_path / "machine").exists()


@pytest.mark.parametrize(
    ("model", "machine"),
    [("gpt-oss-20b", "g6.xlarge"), ("z-image-turbo", "g6e.xlarge"), ("qwen4-35b", "g6e.2xlarge")],
)
def test_up_picks_the_cheapest_machine_that_can_run_the_model(gpu, tmp_path, model, machine):
    assert f"({machine}) for {model}" in gpu("up", model).stdout


def test_a_model_that_no_machine_can_run_is_refused(gpu, tmp_path):
    catalog = yaml.safe_load((tmp_path / "models.yaml").read_text())
    catalog["models"]["huge"] = {"source": "a/b@c", "serve": {"gpu_memory": 999}}
    (tmp_path / "models.yaml").write_text(yaml.safe_dump(catalog))
    assert "needs a bigger machine" in gpu("up", "huge").stderr
    assert "doesn't say how to serve 'gpt-9'" in gpu("up", "gpt-9").stderr
    assert calls(tmp_path) == ""


def test_a_tunnel_that_hangs_is_replaced(gpu, tmp_path):
    running(tmp_path)
    (tmp_path / "hang").touch()
    assert "has been deleted" in gpu("connect").stderr
    assert calls(tmp_path).count("start-session") == 2


@pytest.mark.parametrize(
    ("stage", "problem"),
    [
        ("FAILED to start the model", "the model didn't start"),
        ("model ready", "tunnel isn't getting through"),
    ],
)
def test_connect_says_whats_wrong_instead_of_waiting(gpu, tmp_path, stage, problem):
    running(tmp_path)
    (tmp_path / "console").write_text(
        f"[1.0] cloud-init[9]: stage: loading\n[2.0] cloud-init[9]: stage: {stage}\n"
    )
    result = gpu("connect")
    assert stage in result.stdout
    assert problem in result.stderr


@pytest.mark.parametrize("arguments", [[], ["qwen3.8-27b", "opencode"]])
def test_up_with_the_wrong_arguments_explains_itself(gpu, tmp_path, arguments):
    assert "usage: ai gpu" in gpu("up", *arguments).stderr
    assert calls(tmp_path) == ""


def test_down_deletes_the_machine_and_its_timer(gpu, tmp_path):
    running(tmp_path)
    gpu("extend", "1")
    assert gpu("down").returncode == 0
    assert not (tmp_path / "machine").exists()
    assert not (tmp_path / "timer").exists()


@pytest.mark.parametrize("hours", ["0", "13", "1.5", "-1", "two", ""])
def test_hours_are_checked_before_anything_starts(gpu, tmp_path, hours):
    assert "whole number from 1 to 12" in gpu("up", "qwen3.8-27b", "--hours", hours).stderr
    assert calls(tmp_path) == ""


def test_a_model_is_saved_by_a_machine_with_a_deadline(gpu, tmp_path):
    script = [MODELS_SH]
    assert "isn't marked as saved" in gpu("save", "gpt-9", script=script).stderr
    assert "run-instances" not in calls(tmp_path)

    assert gpu("save", "qwen4-35b", "deepseek-v4.1-flash", script=script).returncode == 0
    assert hours_left(tmp_path) == pytest.approx(12, abs=0.05)
    boot = (tmp_path / "user-data").read_text()
    place = "s3://self-hosted-ai-models-123456789012"
    assert re.search(rf"save_model.py Qwen/Qwen4-35B-A3B-FP8@\w{{40}} {place}/qwen4-35b\n", boot)
    assert re.search(rf"DeepSeek-V4.1-Flash-1214@\w{{40}} {place}/deepseek-v4.1-flash --frozen\n", boot)
    assert len(boot) < 16_000  # AWS's limit
    assert subprocess.run(["bash", "-n", tmp_path / "user-data"], check=False).returncode == 0


def test_a_saving_machine_whose_deadline_cant_be_set_is_deleted(gpu, tmp_path):
    result = gpu("save", "qwen4-35b", script=[MODELS_SH], FAIL="create-schedule")
    assert result.returncode != 0
    assert not (tmp_path / "machine").exists()
