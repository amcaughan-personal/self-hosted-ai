"""A small AWS machine that copies models and servers into a bucket at Amazon: its network is far faster
than a home's, and copying in is free. It deletes itself when it's done. For storage.py."""

import base64
import io
import shlex
import signal
import sys
import tarfile
import time
from typing import TYPE_CHECKING

from connect.ec2 import NAME, REGION, SAVER, SERVERS, account, aws, find_saver, set_timer
from connect.rented import RentError

if TYPE_CHECKING:
    from connect.storage import Job, Storage

HOURS = 12  # at most
TYPE = "c6in.xlarge"  # about $0.25 an hour with its disk. x86, like the servers it builds
IMAGE = "resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"


class TooMany(ValueError):
    pass


def rent(jobs: list[tuple[Job, list[str]]], storage: Storage, frozen: bool) -> None:
    """Start it, with a deadline, and leave it to work."""
    script = _boot_script(jobs, storage, frozen)
    if running := find_saver():
        raise RentError(f"a machine is already saving copies ({running}): wait until it's done")
    tags = f"Tags=[{{Key=Name,Value={SAVER}}},{{Key=Repo,Value=amcaughan-personal/self-hosted-ai}}]"
    machine = ""
    try:  # until its deadline is set, anything that goes wrong (or Ctrl-C) deletes it
        # The GPU machine's settings (no way in, and shutting down deletes it), on a cheap machine.
        started = aws(
            *("ec2", "run-instances", "--launch-template", f"LaunchTemplateName={NAME}"),
            *("--instance-type", TYPE, "--image-id", IMAGE),
            *("--iam-instance-profile", f"Arn=arn:aws:iam::{account()}:instance-profile/{SAVER}"),
            *("--tag-specifications", f"ResourceType=instance,{tags}", f"ResourceType=volume,{tags}"),
            *("--user-data", script, "--query", "Instances[0].InstanceId", "--output", "text"),
        )
        machine = started
        set_timer(machine, time.time() + HOURS * 3600)
    except BaseException:
        _delete(machine)
        raise
    what = ", ".join(f"{job.model}'s {'model' if job.source else 'server'}" for job, _ in jobs)
    print(f"{machine} is saving {what} to {storage.name}, for about $0.25 an hour.")
    print("It deletes itself when it's done. To check: ai backups")


def _delete(machine: str) -> None:
    for stop in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(stop, signal.SIG_IGN)
    print("ai backup: that didn't finish, so deleting the machine", file=sys.stderr)
    try:
        # Even after an error, AWS may have started one, and can take a moment to list it.
        for _ in range(4):
            if found := machine or find_saver():
                aws("ec2", "terminate-instances", "--instance-ids", *found.split())
                return
            time.sleep(5)
    except RentError as error:
        print(
            f"ai backup: COULDN'T DELETE {machine or 'it'}: check the AWS console. {error}", file=sys.stderr
        )


def _boot_script(jobs: list[tuple[Job, list[str]]], storage: Storage, frozen: bool) -> str:
    """What it runs, as root. However that ends, it saves its log and deletes itself."""
    files = {name: (SERVERS / name).read_text() for name in ("save.py", "storage.sh")}
    commands = []
    for job, arguments in jobs:
        command = shlex.join(["python3", "save.py", *arguments, *["--frozen"] * frozen])
        if job.serving:
            files[f"{job.model}.sh"] = job.serving
            build = f". ./storage.sh; . ./{shlex.quote(job.model)}.sh; "
            build += f"build_server {shlex.quote(job.model)} {shlex.quote(job.image)}"
            command = f"({build}) && {command}"
        # One more try carries on from where it stopped.
        commands.append(f"{{ {command}; }} || {{ {command}; }} || echo 'FAILED: {job.model}'")
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(content.encode())
            tar.addfile(entry, io.BytesIO(content.encode()))
    tools = "python3-boto3" + " docker zstd" * any(job.serving for job, _ in jobs)
    script = "\n".join(
        [
            "#!/bin/bash",
            f"export AWS_DEFAULT_REGION={REGION}",
            f"log={shlex.quote(storage.at)}/logs/$(date -u +%Y-%m-%dT%H-%M-%S).log",
            """trap 'aws s3 cp /var/log/cloud-init-output.log "$log"; shutdown -h now' EXIT""",
            "mkdir /opt/save && cd /opt/save",
            f"base64 -d <<<{base64.b64encode(packed.getvalue()).decode()} | tar -xz",
            f"dnf install -y {tools}",
            *["systemctl start docker"] * ("docker" in tools),
            *commands,
        ]
    )
    if len(script) > 16_000:
        raise TooMany("that's too many at once for one machine: save fewer")
    return script
