"""What config.toml and models/ say, and what a connection is: all an agent needs to reach a model,
wherever it runs. That's a URL that speaks the OpenAI chat API, a key, and the model's name there."""

import json
import os
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from connect import options

# What a model.toml can have. The first line is about choosing it.
SECTIONS = {"folder", "alias", "about", "makes", "default", "does", "context"}
SECTIONS |= {"run", "prompt", "options", "hosted", "train"}
USUAL = "huggingface:"  # where a source is if it doesn't say, so it can be left out


@dataclass(frozen=True)
class Connection:
    model: str  # its name here: that of its folder in models/
    backend: str
    base_url: str
    model_id: str  # what the backend calls it
    context: int  # tokens; 0 for a model that makes something else
    api_key: str = field(repr=False)
    settings: dict[str, Any] = field(default_factory=dict)  # sent with every request, unless it makes text
    price: dict[str, float] = field(default_factory=dict)  # dollars per million tokens, if it charges by them
    limit: float = 5.0  # dollars that a session may cost, if it does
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
    for name, model in models.items():
        if unknown := model.keys() - SECTIONS:
            raise ValueError(
                f"models/{name}/model.toml has {', '.join(sorted(unknown))}: see models/README.md"
            )
        for part in ("run", "train"):
            if source := model.get(part, {}).get("source"):
                model[part]["source"] = source.removeprefix(USUAL)
        try:
            options.check(model)
        except ValueError as error:
            raise ValueError(f"models/{name}/model.toml: {error}. See models/README.md") from None
        if model.get("run", {}).get("loras"):
            trained = output_folder(catalog).glob(f"{name}/loras/*/lora.toml")  # by `ai train`
            files = sorted(trained) + sorted(folder.glob(f"models/{name}/loras/*/lora.toml"))
            model["loras"] = {
                file.parent.name: {"folder": file.parent} | tomllib.loads(file.read_text()) for file in files
            }
            for entry in model["loras"].values():
                if "source" not in entry:
                    raise ValueError(f"{entry['folder']}/lora.toml needs a `source`")
                entry["source"] = entry["source"].removeprefix(USUAL)
    taken = [*models, *(model["alias"] for model in models.values() if "alias" in model)]
    if twice := {name for name in taken if taken.count(name) > 1}:
        raise ValueError(f"more than one model is called {' and '.join(sorted(twice))}")
    order = sorted(models, key=lambda name: (not models[name].get("default"), name))
    return catalog | {"models": {name: models[name] for name in order}}


def output_folder(catalog: dict[str, Any]) -> Path:
    """Where what's made is saved."""
    return Path(catalog.get("output", "~/ai-output")).expanduser()


def full_name(catalog: dict[str, Any], name: str) -> str:
    """A model's own name, that of its folder, from its alias. Any other name stays as it is."""
    return next((full for full, model in catalog["models"].items() if model.get("alias") == name), name)


def short_name(catalog: dict[str, Any], model: str) -> str:
    """What to call a model: its alias, if it has one."""
    return catalog["models"].get(model, {}).get("alias", model)


def makes(catalog: dict[str, Any], model: str) -> str:
    """What a model makes: text, images, speech, music, video or transcripts."""
    return catalog["models"].get(model, {}).get("makes", "text")


def served(address: str) -> list[str]:
    """The models that the server at an address has, or none if nothing answers."""
    try:
        with urllib.request.urlopen(f"{address}/models", timeout=5) as response:
            found = [model["id"] for model in json.load(response)["data"] or []]
            return [name.removesuffix(":latest") for name in found]  # Ollama adds that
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
