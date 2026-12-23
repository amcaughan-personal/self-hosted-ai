"""servers/stop-when-idle.sh, which deletes a rented machine that isn't used, with a pretend machine and
clock. Each minute of a story says what the machine is doing."""

import os
import subprocess
from itertools import chain, repeat
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "servers" / "stop-when-idle.sh"
# Each `sleep` is a minute: it moves to the next line of the story. Without one, the test is over.
SLEEP = """#!/bin/bash
read -r minute <"$ROOT/minute"; minute=$((minute + 1)); echo $minute >"$ROOT/minute"
line=$(sed -n "${minute}p" "$ROOT/story"); [ -n "$line" ] || { kill $PPID; exit; }
rm -f "$ROOT/health" "$ROOT/metrics"
add() { echo $(($(cat "$1") + $2)) >"$1"; }
case $line in
  downloading) add "$ROOT/sys/class/net/e0/statistics/rx_bytes" 6000000000 ;;
  reading) read -r _ _ _ _ _ n _ <"$ROOT/proc/diskstats"
    echo "1 0 d 1 1 $((n + 900000)) 1 1 1 5" >"$ROOT/proc/diskstats" ;;
  computing) read -r _ n _ <"$ROOT/proc/stat"; echo "cpu $((n + 6000)) 0 0 9 9 9" >"$ROOT/proc/stat" ;;
  quiet) ;;
  started) touch "$ROOT/opt/started" ;;
  *) touch "$ROOT/health"; echo "$line" >"$ROOT/metrics" ;;
esac
"""
CURL = """#!/bin/bash
cat "$ROOT/${!###*/}" 2>/dev/null
"""
READY = "up"  # it has made nothing yet, and a server for pictures doesn't say so
WAITS = 'vllm_omni:num_requests_running{a="b"} 0.0'


def busy(kind, state="running"):
    return f'{kind}:num_requests_{state}{{model="x"}} 1.0'


def done(number):
    return f'vllm_omni:requests_success_total{{model="x"}} {number}.0'


@pytest.fixture
def after(tmp_path):
    """How many minutes into a story the machine is deleted, or nothing, and what it said."""
    for name, content in {"sleep": SLEEP, "curl": CURL, "shutdown": "#!/bin/sh\nkill $PPID\n"}.items():
        (tmp_path / name).write_text(content)
        (tmp_path / name).chmod(0o755)
    for file, content in {
        "sys/class/net/e0/statistics/rx_bytes": "5000000000",
        "proc/diskstats": "1 0 d 1 1 5 1 1 1 5",
        "proc/stat": "cpu 5 0 0 9 9 9",
        "opt/x": "",
        "console": "",
    }.items():
        (tmp_path / file).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / file).write_text(content + "\n")

    def run(*story):
        lines = list(chain(*story))
        (tmp_path / "minute").write_text("0\n")
        (tmp_path / "story").write_text("\n".join(lines) + "\n")
        env = os.environ | {"PATH": f"{tmp_path}:{os.environ['PATH']}", "ROOT": str(tmp_path)}
        env["CONSOLE"] = str(tmp_path / "console")
        subprocess.run(["bash", SCRIPT], env=env, timeout=50, capture_output=True)
        minute = int((tmp_path / "minute").read_text())
        return minute if minute <= len(lines) else None, (tmp_path / "console").read_text()

    return run


def test_the_30_minutes_begin_when_the_model_is_ready(after):
    assert after(repeat("downloading", 25), repeat(READY, 60))[0] == 25 + 1 + 30


def test_a_slow_start_is_left_alone_but_not_for_ever(after):
    loading = ["downloading", "reading", "computing"] * 40
    assert after(loading[:80], repeat(READY, 20)) == (None, "\n")
    assert after(loading)[0] == 90


@pytest.mark.parametrize(
    "working",
    [busy("vllm"), busy("vllm_omni"), busy("vllm_omni", "waiting"), busy("custom")],
)
def test_a_long_request_isnt_idle(after, working):
    assert after([READY], repeat(working, 50), repeat(WAITS, 20))[0] is None


def test_each_finished_request_starts_the_30_minutes_again(after):
    assert (
        after([READY], repeat(WAITS, 20), repeat(done(1), 25), repeat(done(2), 60))[0] == 1 + 20 + 25 + 1 + 30
    )


def test_a_server_that_dies_is_deleted(after):
    assert after([READY, done(1)], repeat("quiet", 60))[0] == 2 + 1 + 30


def test_it_says_if_the_start_seems_stuck(after):
    minute, said = after(repeat("downloading", 3), repeat("quiet", 9), ["computing"], repeat("quiet", 60))
    assert minute == 3 + 9 + 1 + 30
    assert said.count("may be stuck") == 2 and said.count("working again") == 1


def test_a_failed_start_keeps_its_own_message(after):
    assert after(["downloading", "started"], repeat("quiet", 60)) == (1 + 30, "\n")
