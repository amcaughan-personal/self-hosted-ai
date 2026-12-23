"""Turn a model and a backend, by their names, into a connection.

A connection is all an agent needs to reach a model, wherever it runs: a URL that speaks the
OpenAI chat API, a key, and the model's name there.
"""

import json
import os
import subprocess
import urllib.request
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Connection:
    model: str  # its name here: that of its folder in models/
    backend: str
    base_url: str
    model_id: str  # what the backend calls it
    context: int  # tokens; 0 for a model that makes something else
    api_key: str = field(repr=False)
    settings: dict[str, Any] = field(default_factory=dict)  # sent with every request, unless it makes text
    voice: str = ""  # how to put a description of the voice in the text, for a model that needs that


def load_catalog(folder: Path, own: Path | None = None) -> dict[str, Any]:
    """What's in a folder's config.yaml, and in the user's own file of that format if there is one, plus
    each model in its models/<name>/. The default for what each makes comes first."""
    catalog: dict[str, Any] = {}
    for file in [folder / "config.yaml", own]:
        if file and file.is_file():
            for part, entries in (yaml.safe_load(file.read_text()) or {}).items():
                catalog[part] = catalog.get(part, {}) | entries if isinstance(entries, dict) else entries
    models = {
        file.parent.name: {"folder": file.parent} | yaml.safe_load(file.read_text())
        for file in folder.glob("models/*/model.yaml")
    }
    order = sorted(models, key=lambda name: (not models[name].get("default"), name))
    return catalog | {"models": {name: models[name] for name in order}}


def makes(catalog: dict[str, Any], model: str) -> str:
    """What a model makes: text, images, speech or video."""
    return catalog["models"].get(model, {}).get("makes", "text")


def places(catalog: dict[str, Any], model: str) -> dict[str, str]:
    """Where a model can run, and what it's called there. One that says how to serve it can run on
    ec2, and on this computer if its GPU is big enough; both use its own name."""
    entry = catalog["models"][model]
    found = dict(entry.get("ids", {}))
    if "serve" in entry:
        found.setdefault("ec2", model)
        if own_gpu() >= entry["serve"]["gpu_memory"]:
            found.setdefault("local", model)
    return found


@cache
def own_gpu() -> int:
    """The memory of this computer's biggest NVIDIA GPU, in GB, or 0 without one."""
    try:
        query = ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"]
        sizes = subprocess.run(query, capture_output=True, text=True, check=True).stdout.split()
        return max(round(int(size) / 1024) for size in sizes)
    except OSError, subprocess.CalledProcessError, ValueError:
        return 0


def served(address: str) -> list[str]:
    """The models that the server at an address has, or none if nothing answers."""
    try:
        with urllib.request.urlopen(f"{address}/models", timeout=5) as response:
            return [model["id"] for model in json.load(response)["data"] or []]
    except OSError, ValueError, KeyError:
        return []


def resolve(catalog: dict[str, Any], model: str, backend: str | None = None) -> Connection:
    """The connection for a model on a backend (default: the first one the model lists)."""
    models, backends = catalog["models"], catalog["backends"]
    if model not in models:
        raise ValueError(f"no model {model!r} (have: {', '.join(models)})")
    found = places(catalog, model)
    backend = backend or next(iter(found))
    if backend not in found:
        if backend == "local" and "serve" in models[model]:
            needs = models[model]["serve"]["gpu_memory"]
            raise ValueError(f"to run on this computer, {model} needs an NVIDIA GPU with {needs} GB")
        raise ValueError(f"{model} isn't on {backend!r} (it's on: {', '.join(found)})")
    if backend not in backends:
        raise ValueError(f"no backend {backend!r} (have: {', '.join(backends)})")
    entry = backends[backend]
    context = models[model].get("context", 0)
    return Connection(
        model=model,
        backend=backend,
        base_url=entry["base_url"],
        model_id=found[backend],
        context=min(context, entry.get("context", context)),
        api_key=_key(backend, entry.get("key")),
        settings=models[model].get("settings", {}),
        voice=models[model].get("voice", ""),
    )


def _key(backend: str, spec: dict[str, str] | None) -> str:
    match spec:
        case None:
            return "none"  # clients insist on some value; servers of our own ignore it
        case {"env": variable}:
            if not os.environ.get(variable):
                raise ValueError(f"{backend} needs its API key in ${variable}")
            return os.environ[variable]
        case {"bedrock": region}:
            # Signed locally from the AWS session; lasts up to 12 hours, or until the session ends.
            from aws_bedrock_token_generator import provide_token

            return provide_token(region=region)
        case _:
            raise ValueError(f"{backend}: unknown kind of key {spec!r}")
