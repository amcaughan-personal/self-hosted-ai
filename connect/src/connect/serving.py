"""How to run a model on a GPU of our own: the `serve` part of its entry in models.yaml, as a
container. The scripts in servers/ read it as Bash, from `ai serving <model>` and `ai saved`."""

import shlex
from typing import Any


def serving(catalog: dict[str, Any], name: str) -> str:
    """The container for a model, as Bash variables. The model's place goes between command and
    options: `source`, or a folder that holds a copy."""
    entry = catalog["models"].get(name)
    if not entry or "serve" not in entry:
        own = ", ".join(n for n, model in catalog["models"].items() if "serve" in model)
        raise ValueError(f"models.yaml doesn't say how to serve {name!r} (it does for: {own})")
    serve = entry["serve"]
    names = dict.fromkeys([name, entry.get("ids", {}).get("local", name)])  # `local` may use another
    options = [*serve.get("options", []), "--served-model-name", *names]
    if "context" in entry:
        options += ["--max-model-len", str(entry["context"]), "--enable-auto-tool-choice"]
    return "\n".join(
        [
            f"image={shlex.quote(serve.get('image', catalog['server_image']))}",
            f"source={shlex.quote(entry['source'])}",
            f"command=({shlex.join(serve.get('command', []))})",
            f"options=({shlex.join(options)})",
            f"gpu_memory={int(serve['gpu_memory'])}",
            f"memory={int(serve.get('memory', 0))}",
        ]
    )


def saved(catalog: dict[str, Any]) -> str:
    """What to keep our own copy of, one per line: name, storage (ready or frozen), source."""
    entries = catalog["models"] | catalog.get("archive", {})
    return "\n".join(f"{name} {e['saved']} {e['source']}" for name, e in entries.items() if "saved" in e)
