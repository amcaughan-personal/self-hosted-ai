"""Turn a model and a backend, by their names in models.yaml, into a connection.

A connection is all an agent needs to reach a model, wherever it runs: a URL that speaks the
OpenAI chat API, a key, and the model's name there.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class Connection:
    model: str  # its name in models.yaml
    backend: str
    base_url: str
    model_id: str  # what the backend calls it
    context: int  # tokens; 0 for a model that makes images
    api_key: str = field(repr=False)
    settings: dict[str, Any] = field(default_factory=dict)  # sent with every request for an image


def load_catalog(path: Path, own: Path | None = None) -> dict[str, Any]:
    """What's in models.yaml, plus the user's own file of the same format, if there is one."""
    catalog = yaml.safe_load(path.read_text())
    if own and own.is_file():
        for part, entries in (yaml.safe_load(own.read_text()) or {}).items():
            catalog[part] = catalog.get(part, {}) | entries if isinstance(entries, dict) else entries
    return catalog


def makes_images(catalog: dict[str, Any], model: str) -> bool:
    return catalog["models"].get(model, {}).get("makes") == "images"


def resolve(catalog: dict[str, Any], model: str, backend: str | None = None) -> Connection:
    """The connection for a model on a backend (default: the first one the model lists)."""
    models, backends = catalog["models"], catalog["backends"]
    if model not in models:
        raise ValueError(f"no model {model!r} in models.yaml (have: {', '.join(models)})")
    places = models[model]["ids"]
    backend = backend or next(iter(places))
    if backend not in places:
        raise ValueError(f"{model} isn't on {backend!r} (it's on: {', '.join(places)})")
    if backend not in backends:
        raise ValueError(f"no backend {backend!r} in models.yaml (have: {', '.join(backends)})")
    entry = backends[backend]
    context = models[model].get("context", 0)
    return Connection(
        model=model,
        backend=backend,
        base_url=entry["base_url"],
        model_id=places[backend],
        context=min(context, entry.get("context", context)),
        api_key=_key(backend, entry.get("key")),
        settings=models[model].get("settings", {}),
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
