"""Rented machines and `ai backup`, against a fake `aws`: none may be left without a deadline."""

import json
import os
import pty
import re
import shutil
import signal
import subprocess
import threading
import time
import tomllib
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from aws import disconnect, environment, install
from folders import file

REPO = Path(__file__).parents[2]
AI = shutil.which("ai")


@pytest.fixture
def ec2(tmp_path):
    install(tmp_path)
    catalog = tomllib.loads((REPO / "config.toml").read_text())
    catalog["backends"]["ec2"]["base_url"] = "http://localhost:1/v1"  # nothing answers there
    (tmp_path / "config.toml").write_text(file(catalog))
    shutil.copytree(REPO / "models", tmp_path / "models")

    def run(*args, script=(AI, "ec2"), **env):
        return subprocess.run(
            [*script, *args],
            env=environment(tmp_path) | env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    yield run
    disconnect(tmp_path)


@pytest.fixture
def start(ec2):
    """`ai start`, by a script that may pay."""
    return lambda *args, **env: ec2("start", *args, "--on", "ec2", "--rent", "50", script=(AI,), **env)


@pytest.fixture
def stop(ec2):
    return lambda: ec2("stop", script=(AI,))


def running(tmp_path):
    (tmp_path / "machine").write_text("i-0abc g6.xlarge gpt-oss-20b\n")


def calls(tmp_path):
    return (tmp_path / "calls").read_text() if (tmp_path / "calls").exists() else ""


def hours_left(tmp_path, timer="self-hosted-ai-gpu-stop-i-0abc"):
    expression = (tmp_path / "timers" / timer).read_text().strip()
    deadline = datetime.strptime(expression, "at(%Y-%m-%dT%H:%M:%S)").replace(tzinfo=UTC)
    return (deadline.timestamp() - time.time()) / 3600


def test_up_sets_a_deadline_for_that_machine(start, tmp_path):
    result = start("qwen3.8-27b", "--hours", "2")
    assert "at most about $3.72 for 2 h" in result.stdout
    assert hours_left(tmp_path) == pytest.approx(2, abs=0.05)
    target = json.loads((tmp_path / "target").read_text())
    assert json.loads(target["Input"]) == {"InstanceIds": ["i-0abc"]}
    assert target["RoleArn"] == "arn:aws:iam::123456789012:role/self-hosted-ai-gpu-stop"


@pytest.mark.parametrize("action", ["create-schedule", "list-schedules"])
def test_a_machine_whose_deadline_cant_be_set_is_deleted(start, tmp_path, action):
    assert start("qwen3.8-27b", FAIL=action).returncode != 0
    assert "ec2 terminate-instances" in calls(tmp_path)
    assert not (tmp_path / "machine").exists()


def test_up_tries_each_data_centre_only_when_one_is_full(start, tmp_path):
    result = start("qwen3.8-27b", FAIL="run-instances", ERROR="InsufficientInstanceCapacity")
    assert "no free g6e.xlarge" in result.stderr
    assert calls(tmp_path).count("run-instances") == 2
    start("qwen3.8-27b", FAIL="run-instances", ERROR="Unsupported: not in this zone")
    assert calls(tmp_path).count("run-instances") == 4
    start("qwen3.8-27b", FAIL="run-instances")
    assert calls(tmp_path).count("run-instances") == 5


def test_up_waits_for_the_last_machine_to_be_deleted(start, tmp_path):
    result = start("qwen3.8-27b", FAIL="run-instances", ERROR="VcpuLimitExceeded")
    assert result.stdout.count("Waiting for AWS to finish deleting") == 1
    assert calls(tmp_path).count("run-instances") == 21
    assert "allowance is too small" in result.stderr


def test_a_machine_that_started_despite_an_error_is_deleted(start, tmp_path):
    aws = (tmp_path / "aws").read_text()
    aws = aws.replace(
        "  run-instances) ", "  run-instances) echo 'i-0def g6.xlarge x' >$STATE/late; exit 1; "
    )
    # AWS takes a moment to list it: until it's asked for the third time.
    asked = '"$(tail -3 $STATE/calls | grep -c describe-instances)"'
    late = f"if [ -f $STATE/late ] && [ {asked} = 3 ]; then mv $STATE/late $STATE/machine; fi"
    (tmp_path / "aws").write_text(aws.replace('case "$2" in\n', f'{late}\ncase "$2" in\n', 1))
    assert start("qwen3.8-27b").returncode == 1
    assert "ec2 terminate-instances" in calls(tmp_path)
    assert not (tmp_path / "machine").exists()


def test_connecting_gives_a_machine_without_a_deadline_one(start, tmp_path):
    running(tmp_path)
    assert "has no deadline, so it gets one" in start("gpt-oss-20b").stdout
    assert hours_left(tmp_path) == pytest.approx(4, abs=0.05)


def test_status_shows_the_machine_that_saves_models(ec2, tmp_path):
    (tmp_path / "saver").write_text("i-0fed\n")
    status = ec2("status").stdout
    assert "i-0fed is saving copies of models" in status and "No GPU machine is running" in status


def test_only_one_machine_at_a_time(start, tmp_path):
    running(tmp_path)
    assert "gpt-oss is up there, and only one can be" in start("qwen3.8-27b").stderr
    assert "run-instances" not in calls(tmp_path)
    assert (tmp_path / "machine").exists()


def test_extend_adds_to_the_deadline(ec2, tmp_path):
    running(tmp_path)
    ec2("extend", "2")
    assert "at most about $2.40 more" in ec2("extend", "3").stdout
    assert hours_left(tmp_path) == pytest.approx(5, abs=0.05)
    assert "more than 12 hours" in ec2("extend", "8").stderr
    assert hours_left(tmp_path) == pytest.approx(5, abs=0.05)


def test_an_earlier_machines_timer_doesnt_count(ec2, tmp_path):
    running(tmp_path)
    ec2("extend", "9")
    (tmp_path / "machine").write_text("i-0def g6.xlarge gpt-oss-20b\n")
    assert "WITHOUT a deadline" in ec2("status").stderr
    ec2("extend", "1")
    assert hours_left(tmp_path, "self-hosted-ai-gpu-stop-i-0def") == pytest.approx(1, abs=0.05)
    status = ec2("status").stdout
    assert "is running gpt-oss-20b until" in status
    assert "So far: 30 min, about $0.40, at $0.80 an hour" in status
    assert "Not connected from here" in status


@pytest.fixture
def server(ec2, tmp_path):
    """A model server at the ec2 backend's address, while there's a machine."""

    class Models(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            up = (tmp_path / "machine").exists()
            self.wfile.write(b'{"data": [{"id":"qwen3.8-27b"}]}' if up else b'{"data": []}')

        def log_message(self, *_):
            pass

    server = HTTPServer(("localhost", 0), Models)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    catalog = tomllib.loads((tmp_path / "config.toml").read_text())
    catalog["backends"]["ec2"]["base_url"] = f"http://localhost:{server.server_port}/v1"
    (tmp_path / "config.toml").write_text(file(catalog))
    yield
    server.shutdown()


def test_an_agent_can_use_the_model_thats_up(ec2, start, server, tmp_path):
    (tmp_path / "console").write_text("stage: loading\n")
    assert "ai opencode --model qwen-small --on ec2" in start("qwen3.8-27b", "--hours", "1").stdout
    result = ec2("opencode", "run", "hi", "--hours", script=(AI,))
    assert "run hi --hours on qwen3.8-27b" in result.stdout
    assert "Stop it: ai stop" in result.stderr
    assert (tmp_path / "type").read_text() == "g6e.xlarge\n"
    boot = (tmp_path / "user-data").read_text()
    assert "model=qwen3.8-27b" in boot
    assert "storages=('s3\ts3://self-hosted-ai-models-123456789012\t')" in boot
    assert "--served-model-name qwen3.8-27b" in boot
    assert len(boot) < 16_000  # AWS's limit
    assert subprocess.run(["bash", "-n", tmp_path / "user-data"], check=False).returncode == 0
    assert (tmp_path / "machine").exists()  # closing the agent leaves it running


@pytest.mark.parametrize("how", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_ending_the_connection_closes_the_tunnel_but_leaves_the_machine(server, tmp_path, how):
    (tmp_path / "machine").write_text("i-0abc g6e.xlarge qwen3.8-27b\n")
    (tmp_path / "console").write_text("stage: model ready\n")
    process = subprocess.Popen([AI, "ec2", "hold"], env=environment(tmp_path))
    while not tunnels(tmp_path):
        time.sleep(0.05)
    process.send_signal(how)
    assert process.wait(timeout=10) != 0
    assert not tunnels(tmp_path)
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
def test_stopping_it_before_the_deadline_is_set_deletes_the_machine(ec2, tmp_path, stop):
    aws = (tmp_path / "aws").read_text()
    (tmp_path / "aws").write_text(aws.replace("  list-schedules)", "  list-schedules) /bin/sleep 2;"))
    process = subprocess.Popen([AI, "start", "qwen3.8-27b", "--rent", "50"], env=environment(tmp_path))
    while not (tmp_path / "machine").exists() or "list-schedules" not in calls(tmp_path):
        time.sleep(0.05)
    process.send_signal(stop)
    assert process.wait(timeout=10) != 0
    assert not (tmp_path / "machine").exists()


@pytest.mark.parametrize(
    ("model", "machine"),
    [("gpt-oss-20b", "g6.xlarge"), ("z-image-turbo", "g6e.xlarge"), ("qwen4-35b", "g6e.2xlarge")],
)
def test_up_picks_the_cheapest_machine_that_can_run_the_model(start, tmp_path, model, machine):
    assert f"({machine}) for {model}" in start(model).stdout


def at_a_terminal(tmp_path, answer, *command):
    """Run `ai` as a person would, and give its question an answer."""
    ours, theirs = pty.openpty()
    os.write(ours, f"{answer}\n".encode())
    process = subprocess.run(
        [AI, *command],
        env=environment(tmp_path),
        stdin=theirs,
        stderr=theirs,
        stdout=subprocess.PIPE,
        timeout=20,
    )
    os.close(theirs)
    said = os.read(ours, 100_000).decode()
    os.close(ours)
    return process.stdout.decode(), said


HI = ("opencode", "run", "hi", "--model", "qwen3.8-27b", "--on", "ec2")


def test_a_model_that_isnt_running_is_rented_only_if_you_agree(server, tmp_path):
    for answer in ("n", ""):
        output, said = at_a_terminal(tmp_path, answer, *HI)
        assert "Rent a machine for qwen-small? It's $1.86 an hour" in said
        assert "opencode" not in output
        assert "run-instances" not in calls(tmp_path)

    (tmp_path / "console").write_text("stage: loading\n")
    output, _ = at_a_terminal(tmp_path, "y", *HI)
    assert "run hi on qwen3.8-27b" in output
    assert hours_left(tmp_path) == pytest.approx(4, abs=0.05)
    assert (tmp_path / "machine").exists()


def test_a_script_is_never_asked_and_never_rents(ec2, server, tmp_path):
    result = ec2(*HI, script=(AI,))
    assert "qwen3.8-27b isn't running on ec2: ai start qwen3.8-27b --on ec2" in result.stderr
    assert result.returncode == 1
    assert "run-instances" not in calls(tmp_path)


def test_another_model_on_the_machine_is_left_alone(server, tmp_path):
    running(tmp_path)
    catalog = (tmp_path / "config.toml").read_text()
    (tmp_path / "config.toml").write_text(re.sub(r"localhost:\d+/v1", "localhost:1/v1", catalog))
    _, said = at_a_terminal(tmp_path, "", *HI)
    assert "Replace it with qwen-small? Then its machine is deleted" in said
    assert (tmp_path / "machine").exists()


def test_a_model_that_no_machine_can_run_is_refused(start, tmp_path):
    shutil.copytree(tmp_path / "models/gpt-oss-20b", tmp_path / "models/huge")
    (tmp_path / "models/huge/model.toml").write_text('run = {source = "a/b@c", gpu_memory = 999}')
    assert "huge needs a GPU with 999 GB" in start("huge").stderr
    assert "no model 'gpt-9'" in start("gpt-9").stderr
    assert calls(tmp_path) == ""


def test_a_tunnel_that_hangs_is_replaced(start, tmp_path):
    running(tmp_path)
    (tmp_path / "hang").touch()
    assert "has been deleted" in start("gpt-oss-20b").stderr
    assert calls(tmp_path).count("start-session") == 2


def test_a_tunnel_that_outlives_its_machine_is_closed(server, tmp_path):
    (tmp_path / "machine").write_text("i-0abc g6e.xlarge qwen3.8-27b\n")
    (tmp_path / "console").write_text("stage: model ready\n")  # and the tunnel stays open by itself
    process = subprocess.Popen(
        [AI, "ec2", "hold"], env=environment(tmp_path), stderr=subprocess.PIPE, text=True
    )
    while not tunnels(tmp_path):
        time.sleep(0.05)
    (tmp_path / "machine").unlink()
    assert "has been deleted" in process.communicate(timeout=20)[1]
    assert not tunnels(tmp_path)


def test_a_machine_that_aws_misses_once_isnt_taken_for_deleted(start, tmp_path):
    running(tmp_path)
    (tmp_path / "hang").touch()
    (tmp_path / "missed").touch()
    start("gpt-oss-20b")
    assert not (tmp_path / "missed").exists()
    assert calls(tmp_path).count("start-session") == 2


@pytest.mark.parametrize(
    ("stage", "problem"),
    [
        ("FAILED to start the model", "the model didn't start"),
        ("model ready", "tunnel isn't getting through"),
    ],
)
def test_connect_says_whats_wrong_instead_of_waiting(start, tmp_path, stage, problem):
    running(tmp_path)
    (tmp_path / "console").write_text(
        f"[1.0] cloud-init[9]: stage: loading\n[2.0] cloud-init[9]: stage: {stage}\n"
    )
    result = start("gpt-oss-20b")
    assert stage in result.stdout
    assert problem in result.stderr


@pytest.mark.parametrize("arguments", [["qwen3.8-27b", "opencode"], ["--rent", "none"], ["--rent", "-1"]])
def test_the_wrong_arguments_start_nothing(start, tmp_path, arguments):
    assert "usage: ai start" in start(*arguments).stderr
    assert calls(tmp_path) == ""


def test_down_deletes_the_machine_and_its_timer(ec2, stop, tmp_path):
    running(tmp_path)
    ec2("extend", "1")
    assert stop().returncode == 0
    assert not (tmp_path / "machine").exists()
    assert not list((tmp_path / "timers").iterdir())


def test_two_machines_are_both_shown_and_deleted(ec2, stop, tmp_path):
    running(tmp_path)
    ec2("extend", "9")
    with (tmp_path / "machine").open("a") as machines:
        machines.write("i-0def g6e.xlarge z-image-turbo\n")
    status = ec2("status")
    assert "i-0abc (g6.xlarge) is running gpt-oss-20b until" in status.stdout
    assert "2 machines" in status.stdout
    assert "i-0def is running WITHOUT a deadline" in status.stderr
    down = stop().stdout
    assert "Deleted i-0abc" in down and "Deleted i-0def" in down
    assert not (tmp_path / "machine").exists()


def test_stopping_it_leaves_another_terminals_machine(ec2, tmp_path):
    aws = (tmp_path / "aws").read_text()
    slow = "echo 'i-0def g6.xlarge gpt-oss-20b' >>\"$STATE/machine\"; /bin/sleep 2; echo i-0def; exit; "
    (tmp_path / "aws").write_text(aws.replace("  run-instances) ", f"  run-instances) {slow}"))
    process = subprocess.Popen([AI, "start", "qwen3.8-27b", "--rent", "50"], env=environment(tmp_path))
    while not (tmp_path / "machine").exists():
        time.sleep(0.05)
    other = (tmp_path / "machine").read_text()
    (tmp_path / "timers").mkdir()
    (tmp_path / "timers/self-hosted-ai-gpu-stop-i-0abc").write_text("at(2030-01-01T00:00:00)\n")
    (tmp_path / "machine").write_text(f"i-0abc g6.xlarge gpt-oss-20b\n{other}")
    process.send_signal(signal.SIGTERM)
    assert process.wait(timeout=10) != 0
    assert (tmp_path / "machine").read_text() == "i-0abc g6.xlarge gpt-oss-20b\n"


@pytest.mark.parametrize("hours", ["0", "13", "-1", "two", ""])
def test_hours_are_checked_before_anything_starts(start, tmp_path, hours):
    assert "from 0.5 to 12" in start("qwen3.8-27b", "--hours", hours).stderr
    assert calls(tmp_path) == ""


def test_copies_are_saved_by_a_machine_with_a_deadline(ec2, tmp_path):
    ai = (AI,)
    assert "nothing says where 'gpt-9' comes from" in ec2("save", "gpt-9", "--to", "s3", script=ai).stderr
    assert "run-instances" not in calls(tmp_path)

    done = ec2("save", "qwen4-35b", "voxcpm2", "--to", "s3", script=ai)
    assert "i-0abc is saving qwen4-35b's model, qwen4-35b's server, voxcpm2's model" in done.stdout
    assert hours_left(tmp_path) == pytest.approx(12, abs=0.05)
    boot = (tmp_path / "user-data").read_text()
    place = "s3://self-hosted-ai-models-123456789012"
    assert re.search(rf"save.py model Qwen/Qwen4-35B-A3B-FP8@\w{{40}} {place}/qwen4-35b;", boot)
    image = "self-hosted-ai:voxcpm2"
    server = rf"{image}\) && python3 save.py server {image} \w+ {place}/servers/voxcpm2;"
    assert re.search(server, boot)
    assert "dnf install -y python3-boto3 docker zstd" in boot
    assert len(boot) < 16_000  # AWS's limit
    assert subprocess.run(["bash", "-n", tmp_path / "user-data"], check=False).returncode == 0


def test_a_huge_model_can_be_frozen(ec2, tmp_path):
    ec2("save", "deepseek-v4.1-flash", "--to", "s3", "--frozen", script=(AI,))
    boot = (tmp_path / "user-data").read_text()
    assert re.search(r"DeepSeek-V4.1-Flash-1214@\w{40} \S+/deepseek-v4.1-flash --frozen;", boot)
    assert "docker" not in boot.split("| tar")[1]


@pytest.mark.parametrize("action", ["create-schedule", "list-schedules"])
def test_a_saving_machine_whose_deadline_cant_be_set_is_deleted(ec2, tmp_path, action):
    result = ec2("save", "qwen4-35b", "--to", "s3", script=(AI,), FAIL=action)
    assert result.returncode != 0
    assert not (tmp_path / "machine").exists()


def test_only_one_machine_saves_at_a_time(ec2, tmp_path):
    (tmp_path / "saver").write_text("i-0fed\n")
    assert "already saving copies (i-0fed)" in ec2("save", "qwen4-35b", "--to", "s3", script=(AI,)).stderr
    assert "run-instances" not in calls(tmp_path)
