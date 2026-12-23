"""What the places that can start a model (ec2.py, local.py) share."""

import subprocess
import sys
from typing import Any

from connect.catalog import makes


def ask(question: str) -> bool:
    print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def example(catalog: dict[str, Any], model: str, backend: str) -> str:
    commands = {
        "images": 'ai image "a red fox"',
        "speech": 'ai speech "Hello there."',
        "video": 'ai video "a red fox running"',
    }
    command = commands.get(makes(catalog, model), "ai opencode")
    return f"{command} --model {model} --on {backend}"


def run_agent(command: list[str], model: str, backend: str) -> int:
    return subprocess.run(
        [sys.executable, "-m", "connect", *command, "--model", model, "--on", backend]
    ).returncode
