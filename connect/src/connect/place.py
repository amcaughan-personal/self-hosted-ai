"""What the places that can start a model (ec2.py, local.py) share."""

import subprocess
import sys
from typing import Any

from connect.catalog import makes_images


def ask(question: str) -> bool:
    print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def example(catalog: dict[str, Any], model: str, backend: str) -> str:
    command = 'ai image "a red fox"' if makes_images(catalog, model) else "ai opencode"
    return f"{command} --model {model} --on {backend}"


def run_agent(command: list[str], model: str, backend: str) -> int:
    return subprocess.run(
        [sys.executable, "-m", "connect", *command, "--model", model, "--on", backend]
    ).returncode
