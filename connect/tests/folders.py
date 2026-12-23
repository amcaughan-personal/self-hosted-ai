"""Writes a catalog as the folder that `ai` reads: config.toml, and models/<name>/model.toml."""

import json
from pathlib import Path
from typing import Any


def toml(value: Any) -> str:
    """Python can read TOML but not write it. JSON is the same, except for what's in braces."""
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{json.dumps(k)} = {toml(v)}" for k, v in value.items()) + " }"
    return json.dumps(value)


def file(entries: dict[str, Any]) -> str:
    return "\n".join(f"{json.dumps(name)} = {toml(value)}" for name, value in entries.items())


def write(folder: Path, catalog: dict[str, Any]) -> Path:
    (folder / "config.toml").write_text(file({k: v for k, v in catalog.items() if k != "models"}))
    for name, model in catalog["models"].items():
        (folder / "models" / name).mkdir(parents=True, exist_ok=True)
        (folder / "models" / name / "model.toml").write_text(file(model))
    return folder
