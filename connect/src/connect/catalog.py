"""What config.toml and models/ say, and what a connection is: all an agent needs to reach a model,
wherever it runs. That's a URL that speaks the OpenAI chat API, a key, and the model's name there."""

import json
import os
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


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
    """What's in a folder's config.toml, and in the user's own file of that format if there is one, plus
    each model in its models/<name>/. The default for what each makes comes first."""
    catalog: dict[str, Any] = {}
    for file in [folder / "config.toml", own]:
        if file and file.is_file():
            for part, entries in tomllib.loads(file.read_text()).items():
                catalog[part] = catalog.get(part, {}) | entries if isinstance(entries, dict) else entries
    models = {
        file.parent.name: {"folder": file.parent} | tomllib.loads(file.read_text())
        for file in folder.glob("models/*/model.toml")
    }
    order = sorted(models, key=lambda name: (not models[name].get("default"), name))
    return catalog | {"models": {name: models[name] for name in order}}


def makes(catalog: dict[str, Any], model: str) -> str:
    """What a model makes: text, images, speech, video or transcripts."""
    return catalog["models"].get(model, {}).get("makes", "text")


def served(address: str) -> list[str]:
    """The models that the server at an address has, or none if nothing answers."""
    try:
        with urllib.request.urlopen(f"{address}/models", timeout=5) as response:
            return [model["id"] for model in json.load(response)["data"] or []]
    except OSError, ValueError, KeyError:
        return []


def api_key(backend: str, spec: dict[str, str] | None) -> str:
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
            from botocore.exceptions import BotoCoreError, ClientError

            try:
                return provide_token(region=region)
            except (BotoCoreError, ClientError) as error:
                raise ValueError(
                    f"{backend} needs AWS, and signing in to it failed: {error}\n"
                    "Try `aws sso login`, or a model that isn't on it (`ai models`)"
                ) from None
        case _:
            raise ValueError(f"{backend}: unknown kind of key {spec!r}")
