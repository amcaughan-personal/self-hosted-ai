"""Writes a catalog as the folder that `ai` reads: config.yaml, and models/<name>/model.yaml."""

from pathlib import Path
from typing import Any

import yaml


def write(folder: Path, catalog: dict[str, Any]) -> Path:
    rest = {part: entries for part, entries in catalog.items() if part != "models"}
    (folder / "config.yaml").write_text(yaml.safe_dump(rest, sort_keys=False))
    for name, model in catalog["models"].items():
        (folder / "models" / name).mkdir(parents=True, exist_ok=True)
        (folder / "models" / name / "model.yaml").write_text(yaml.safe_dump(model, sort_keys=False))
    return folder
