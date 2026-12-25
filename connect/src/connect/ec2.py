"""The `ec2` backend on a rented AWS machine, serving one model with servers/gpu.sh.

It has no open ports: a Session Manager tunnel makes it the backend's address in config.toml. Its
deadline is a timer in AWS. Uses the `aws` command, which already knows how you sign in.
"""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from connect.rented import Machine, NothingRented, Rented, RentError, Size
from connect.tunnel import Tunnel

SERVERS = Path(__file__).parents[3] / "servers"
REGION = "us-east-2"
NAME = "self-hosted-ai-gpu"  # the launch template, the machine's Name tag and its role
STOP = f"{NAME}-stop"  # the role that timers use, and how the name of each one begins
SAVER = "self-hosted-ai-model-saver"  # the Name tag and role of the machine that saves copies


class Ec2(Rented):
    name = "ec2"
    what = "an AWS machine"
    company = "AWS"
    sizes = [
        Size("g6.xlarge", 24, 16, 80),
        Size("g6e.xlarge", 48, 32, 186),
        Size("g6e.2xlarge", 48, 64, 224),
    ]

    def machines(self) -> list[Machine]:
        found = aws(
            *("ec2", "describe-instances", "--output", "text", "--query"),
            "Reservations[].Instances[]"
            ".[InstanceId, InstanceType, Tags[?Key==`Model`].Value | [0], LaunchTime]",
            *("--filters", f"Name=tag:Name,Values={NAME}"),
            "Name=instance-state-name,Values=pending,running,stopping,stopped",
        )
        return [Machine(*line.split()) for line in found.splitlines()]

    def start(self, model: str, size: Size, serving: str) -> Machine:
        boot_script = _boot_script(model, serving)
        query = ("--query", "Subnets[].SubnetId", "--output", "text")
        subnets = aws(
            "ec2", "describe-subnets", "--filters", "Name=default-for-az,Values=true", *query
        ).split()
        tags = {"Name": NAME, "Repo": "amcaughan-personal/self-hosted-ai", "Model": model}
        tagged = ",".join(f"{{Key={key},Value={value}}}" for key, value in tags.items())
        for attempt in range(21):
            if attempt:
                if attempt == 1:
                    print(
                        "Waiting for AWS to finish deleting the last machine; this can take several minutes."
                    )
                    sys.stdout.flush()
                time.sleep(30)
            problem = "no subnets"
            for subnet in subnets:
                try:
                    started = aws(
                        *("ec2", "run-instances", "--launch-template", f"LaunchTemplateName={NAME}"),
                        *("--instance-type", size.type, "--subnet-id", subnet, "--user-data", boot_script),
                        *("--tag-specifications", f"ResourceType=instance,Tags=[{tagged}]"),
                        f"ResourceType=volume,Tags=[{tagged}]",
                        *("--query", "Instances[0].InstanceId", "--output", "text"),
                    )
                    return Machine(started, size.type, model, datetime.now(UTC).isoformat())
                except RentError as error:
                    problem = str(error)
                # Each subnet is a different data centre: if one has no such GPU free, or at all, another may.
                if "InsufficientInstanceCapacity" not in problem and "Unsupported" not in problem:
                    break
            if "InsufficientInstanceCapacity" in problem:
                raise NothingRented(f"AWS has no free {size.type} right now; try again later")
            # The last machine uses up the account's GPU allowance until AWS has finished deleting it.
            if "VcpuLimitExceeded" not in problem:
                break
        else:
            raise NothingRented(
                f"{problem}\nIf no machine was being deleted, this account's allowance is too small: ask AWS"
                ' for more, under Service Quotas > EC2 > "Running On-Demand G and VT instances"'
            )
        raise RentError(problem)

    def delete(self, machines: list[Machine]) -> None:
        aws("ec2", "terminate-instances", "--instance-ids", *(machine.id for machine in machines))
        # Its timer would only try to delete a machine that's gone, but there's no reason to keep it.
        for machine in machines:
            with contextlib.suppress(RentError):
                aws("scheduler", "delete-schedule", "--name", _timer(machine.id))

    def deadline(self, machine: Machine) -> float | None:
        if not has_timer(machine.id):
            return None
        query = ("--query", "ScheduleExpression", "--output", "text")
        timer = aws("scheduler", "get-schedule", "--name", _timer(machine.id), *query)
        at = re.match(r"at\((.*?)\)", timer)
        if not at:
            raise RentError(f"can't read the timer {_timer(machine.id)}: {timer}")
        return datetime.fromisoformat(at[1]).replace(tzinfo=UTC).timestamp()

    def set_deadline(self, machine: Machine, deadline: float) -> None:
        set_timer(machine.id, deadline)

    def connect(self, machine: Machine, port: int) -> Tunnel:
        command = ["aws", "ssm", "start-session", "--target", machine.id]
        command += ["--document-name", "AWS-StartPortForwardingSession", "--parameters"]
        command += [f"portNumber=8000,localPortNumber={port}", "--region", REGION]
        return Tunnel(machine, self.machines, lambda: command)

    def stage(self, machine: Machine) -> str:
        """From AWS's copy of its console, which works without the tunnel."""
        query = ("--query", "Output", "--output", "text")
        try:
            console = aws("ec2", "get-console-output", "--latest", "--instance-id", machine.id, *query)
        except RentError:
            return ""
        stages = re.findall(r"stage: ([^\r\n]*)", console)
        return stages[-1].strip() if stages else ""

    def shell(self, machine: Machine) -> None:
        os.execvpe("aws", ["aws", "ssm", "start-session", "--target", machine.id], _environment())

    def check_tools(self) -> None:
        if not shutil.which("session-manager-plugin"):
            raise RentError(
                "the tunnel needs AWS's Session Manager plugin: https://docs.aws.amazon.com/systems-manager"
                "/latest/userguide/session-manager-working-with-install-plugin.html"
            )

    def notes(self) -> None:
        if saver := find_saver():
            print(
                f"{saver} is saving copies of models, for about $0.25 an hour. It deletes itself when done."
            )


def _environment(region: str | None = REGION) -> dict[str, str]:
    return os.environ | {"AWS_PAGER": ""} | ({"AWS_REGION": region} if region else {})


def aws(*arguments: str, region: str | None = REGION) -> str:
    try:
        result = subprocess.run(
            ["aws", *arguments],
            env=_environment(region),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        raise RentError("this needs the AWS CLI: see Set up in the README") from None
    if result.returncode:
        raise RentError(result.stderr.strip() or f"aws {arguments[0]} {arguments[1]} failed")
    return result.stdout.strip()


def account() -> str:
    return aws("sts", "get-caller-identity", "--query", "Account", "--output", "text")


def _timer(machine: str) -> str:
    return f"{STOP}-{machine}"


def has_timer(machine: str) -> bool:
    query = ("--query", "Schedules[].Name", "--output", "text")
    return bool(aws("scheduler", "list-schedules", "--name-prefix", _timer(machine), *query))


def set_timer(machine: str, deadline: float) -> None:
    """Have AWS delete a machine then, whatever happens. Setting it again moves it."""
    exists = has_timer(machine)
    target = {
        "Arn": "arn:aws:scheduler:::aws-sdk:ec2:terminateInstances",
        "RoleArn": f"arn:aws:iam::{account()}:role/{STOP}",
        "Input": json.dumps({"InstanceIds": [machine]}),
    }
    aws(
        *("scheduler", "update-schedule" if exists else "create-schedule"),
        *("--name", _timer(machine)),
        *("--schedule-expression", f"at({datetime.fromtimestamp(deadline, UTC):%Y-%m-%dT%H:%M:%S})"),
        *("--flexible-time-window", "Mode=OFF", "--action-after-completion", "DELETE"),
        *("--target", json.dumps(target)),
    )


def find_saver() -> str:
    """The machine that saver.py rents, if one is running."""
    return aws(
        *("ec2", "describe-instances", "--query", "Reservations[].Instances[].InstanceId"),
        *("--output", "text", "--filters", f"Name=tag:Name,Values={SAVER}"),
        "Name=instance-state-name,Values=pending,running,stopping,stopped",
    )


def _boot_script(model: str, serving: str) -> str:
    files = {name: (SERVERS / name).read_text() for name in ("stop-when-idle.sh", "storage.sh", "gpu.sh")}
    files["serving.sh"] = serving.replace("{account}", account())
    lines = ["#!/bin/bash", f"model={model}"]
    for name, content in files.items():
        lines += [f"cat >/opt/{name} <<'END_OF_FILE'", content, "END_OF_FILE"]
    return "\n".join([*lines, (SERVERS / "ec2-boot.sh").read_text()])
