"""`ai local`: the `local` backend, a model server on this computer.

It's the server that the model's file names (servers/<name>.sh) if this computer has the GPU that it
needs, and otherwise Ollama (servers/ollama.sh). All answer at the same address, one at a time."""

import argparse
import os
import subprocess
import sys
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from connect.catalog import full_name, served
from connect.place import ask, example, run_agent

SERVERS = Path(__file__).parents[3] / "servers"

HELP = """\
ai local: run a model on this computer.

Usage:
  ai local up <model> [-- <agent>...]    start it. With an agent, open that on it, in this folder
  ai local status                        what's running?
  ai local down                          stop it. Downloaded models are kept

Example:
  ai local up gpt-oss-20b -- opencode

With an NVIDIA GPU that's big enough, it runs the model as it is. Otherwise, it uses a compressed
copy that needs no GPU, if its model.toml names one: slower, and only for small models. Some never
need a GPU. One model runs at a time. Needs Docker.
"""


def main(catalog: dict[str, Any], arguments: list[str]) -> int:
    split = arguments.index("--") if "--" in arguments else len(arguments)
    arguments, agent = arguments[:split], arguments[split + 1 :]
    if not arguments or arguments[0] in ("help", "-h", "--help"):
        print(HELP, end="")
        return 0 if arguments else 2
    parser = argparse.ArgumentParser(prog="ai local", usage="ai local <command> (see `ai local help`)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("up", usage="ai local up <model> [-- <agent>...]").add_argument("model")
    commands.add_parser("status")
    commands.add_parser("down")
    args = parser.parse_args(arguments)
    if args.command == "up":
        args.model = full_name(catalog, args.model)
    if agent and args.command != "up":
        parser.error(f"{args.command} doesn't take an agent")

    address = catalog["backends"]["local"]["base_url"]
    try:
        match args.command:
            case "up":
                _up(catalog, args.model)
                if agent:
                    return run_agent(agent, args.model, "local")
                _say_ready(catalog, args.model)
            case "status":
                running = served(address)
                print(f"Running at {address}: {', '.join(running)}" if running else "Nothing is running.")
            case "down":
                _down()
                print("Stopped.")
    except (ValueError, RuntimeError) as error:
        print(f"ai local: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


def offer(catalog: dict[str, Any], model: str, command: list[str]) -> int:
    """Start the model if the user agrees, then run the command on it."""
    if not command and model in served(catalog["backends"]["local"]["base_url"]):
        _say_ready(catalog, model)
        return 0
    if not ask(f"{model} isn't running on this computer. Start it? The first time, it's downloaded."):
        return 1
    _up(catalog, model)
    if command:
        return run_agent(command, model, "local")
    _say_ready(catalog, model)
    return 0


def _say_ready(catalog: dict[str, Any], model: str) -> None:
    address = catalog["backends"]["local"]["base_url"]
    print(f"Ready. For example:\n  {example(catalog, model, 'local')}")
    print("Or point any tool that speaks the OpenAI API at it (any API key will do):")
    print(f"  address {address}, model {model}")
    print("To stop it: ai local down")


def fits(needs: dict[str, Any]) -> bool:
    return own_gpu() >= int(needs.get("gpu_memory", 0))


def price(_: dict[str, Any]) -> str:
    return ""


def about() -> tuple[str, str]:
    return "this computer", "free" if own_gpu() else "free, slow"


def running() -> list[str]:
    return []  # whatever is, answers at its address


def so_far() -> str:
    return ""


@cache
def own_gpu() -> int:
    """The memory of this computer's biggest NVIDIA GPU, in GB, or 0 without one."""
    try:
        query = ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"]
        sizes = subprocess.run(query, capture_output=True, text=True, check=True).stdout.split()
        return max(round(int(size) / 1024) for size in sizes)
    except OSError, subprocess.CalledProcessError, ValueError:
        return 0


def _up(catalog: dict[str, Any], model: str) -> None:
    entry = catalog["models"].get(model)
    if not entry:
        raise ValueError(f"no model {model!r}")
    serve = entry.get("serve")
    small = entry.get("ids", {}).get("local")
    if serve and fits(serve):
        command = [SERVERS / f"{serve.get('server', 'gpu')}.sh", "up", model]
    elif small:
        command = [SERVERS / "ollama.sh", "up", small]
    elif serve:
        needs = f"an NVIDIA GPU with {serve['gpu_memory']} GB"
        raise ValueError(f"{model} needs {needs}, and this computer {_has()}")
    else:
        raise ValueError(f"{model} can't run on this computer")
    _down()
    address = catalog["backends"]["local"]["base_url"]
    print(f"Starting {model} on this computer...", flush=True)
    environment = os.environ | {"PORT": str(urlsplit(address).port)}
    if subprocess.run(command, env=environment).returncode:
        raise RuntimeError("that didn't start (is Docker running?)")


def _has() -> str:
    return f"has {own_gpu()} GB" if own_gpu() else "has none"


def _down() -> None:
    for server in ("ollama.sh", "gpu.sh", "container.sh"):
        subprocess.run([SERVERS / server, "down"], capture_output=True)
