"""A pretend AWS, for tests of what rents machines: an `aws` command that keeps everything in a folder."""

import contextlib
import os
import signal
from pathlib import Path

# Keeps the machine as a file, each timer in timers/, and logs each call. FAIL names an action that fails.
FAKE_AWS = """#!/usr/bin/env bash
echo "$1 $2" >>"$STATE/calls"
arg() { while [ $# -gt 1 ]; do [ "$1" = "$name" ] && echo "$2"; shift; done; }
if [ "$2" = "${FAIL:-}" ]; then echo "${ERROR:-AccessDenied}" >&2; exit 1; fi
case "$2" in
  describe-instances) # it was started half an hour ago
    case "$*" in *model-saver*) cat "$STATE/saver" 2>/dev/null; exit 0 ;; esac
    # missed: AWS leaves it out of the list once, after the tunnel has closed
    if [ -f "$STATE/missed" ] && grep -q start-session "$STATE/calls"; then rm "$STATE/missed"; exit 0; fi
    if [ -f "$STATE/machine" ]; then sed "s/$/ $(date -Iseconds -d '-30 min')/" "$STATE/machine"; fi ;;
  describe-subnets) printf 'subnet-a\\tsubnet-b\\n' ;;
  run-instances) name=--user-data arg "$@" >"$STATE/user-data"; name=--instance-type arg "$@" >"$STATE/type"
    model=$(grep -oE 'Key=Model,Value=[^},]+' <<<"$*" | head -1)
    echo "i-0abc $(cat "$STATE/type") ${model#*Value=}" >"$STATE/machine"; echo i-0abc ;;
  terminate-instances) name=--instance-ids; sed -i "/^$(arg "$@") /d" "$STATE/machine"
    [ -s "$STATE/machine" ] || rm "$STATE/machine" ;;
  get-caller-identity) echo 123456789012 ;;
  list-schedules) name=--name-prefix; ls "$STATE/timers" 2>/dev/null | grep "^$(arg "$@")" || true ;;
  get-schedule) name=--name; cat "$STATE/timers/$(arg "$@")" ;;
  create-schedule | update-schedule)
    name=--target arg "$@" >"$STATE/target"
    mkdir -p "$STATE/timers"
    name=--schedule-expression arg "$@" >"$STATE/timers/$(name=--name arg "$@")" ;;
  delete-schedule) name=--name; rm "$STATE/timers/$(arg "$@")" ;;
  get-console-output) cat "$STATE/console" 2>/dev/null || true ;;
  start-session)
    if [ -f "$STATE/console" ]; then echo "Waiting for connections"; exec /bin/sleep 60; fi
    if [ -f "$STATE/hang" ]; then rm "$STATE/hang"; exec /bin/sleep 60; fi
    rm -f "$STATE/machine" ;; # so that `connect` ends
esac
"""


def install(folder: Path) -> None:
    for name, content in {
        "aws": FAKE_AWS,
        "session-manager-plugin": "#!/bin/sh\n",
        "opencode": '#!/bin/sh\necho "opencode $* on $OPENAI_MODEL"\n',
    }.items():
        (folder / name).write_text(content)
        (folder / name).chmod(0o755)
    # Python reads this file when it starts: waiting takes no time in these tests.
    (folder / "sitecustomize.py").write_text(
        "import time\nreal = time.sleep\ntime.sleep = lambda seconds: real(min(seconds, 0.05))\n"
    )


def environment(folder: Path) -> dict[str, str]:
    return os.environ | {
        "PATH": f"{folder}:{os.environ['PATH']}",
        "PYTHONPATH": str(folder),
        "AI_CONFIG": str(folder),
        "STATE": str(folder),
        "XDG_STATE_HOME": str(folder / "state"),
    }


def disconnect(folder: Path) -> None:
    """End the connection that stays open in the background, if there is one."""
    lock = folder / "state/self-hosted-ai/ec2.lock"
    with contextlib.suppress(OSError, ValueError):
        pid = int(lock.read_text())
        if str(folder).encode() in Path(f"/proc/{pid}/environ").read_bytes():
            os.kill(pid, signal.SIGTERM)
