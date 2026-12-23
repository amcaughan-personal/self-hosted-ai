"""The `local` backend, a model server on this computer.

It's the server that the model's file names (servers/<name>.sh) if this computer has the GPU that it
needs, and otherwise Ollama (servers/ollama.sh). All answer at the same address, one at a time."""

import os
import subprocess
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from connect.catalog import served
from connect.place import Up

SERVERS = Path(__file__).parents[3] / "servers"


def main(catalog: dict[str, Any], arguments: list[str]) -> int:
    print("There's nothing special about this computer: ai start <model> --on local, ai status, ai stop")
    return 0 if arguments == ["help"] else 2


def begin(catalog: dict[str, Any], model: str, hours: float | None = None, most: float | None = None) -> None:
    if not (up := now(catalog)) or up.model != model:
        _up(catalog, model)


def now(catalog: dict[str, Any], certain: bool = False) -> Up | None:
    found = served(catalog["backends"]["local"]["base_url"])
    for name, model in catalog["models"].items():
        if "run" in model and name in found:
            return Up(name, True, "")
    return None


def fits(needs: dict[str, Any]) -> bool:
    return "ollama" in needs or _fits_gpu(needs)


def _fits_gpu(needs: dict[str, Any]) -> bool:
    return own_gpu() >= needs.get("gpu_memory", 1)


def price(_: dict[str, Any]) -> str:
    return ""


def about() -> tuple[str, str]:
    return "this computer", "free" if own_gpu() else "free, slow"


def end(catalog: dict[str, Any]) -> None:
    _down()
    print("Stopped.")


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
    needs = entry.get("run")
    if needs and _fits_gpu(needs):
        command = [SERVERS / ("gpu.sh" if needs["gpu_memory"] else "container.sh"), "up", model]
    elif needs and "ollama" in needs:
        command = [SERVERS / "ollama.sh", "up", needs["ollama"], model]
    elif needs:
        needs = f"an NVIDIA GPU with {needs['gpu_memory']} GB"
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
