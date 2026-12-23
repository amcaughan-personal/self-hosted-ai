"""How to run a model on a GPU of our own: its Dockerfile, and what its model.toml says. The
scripts in servers/ read it as Bash, from `ai serving <model>`."""

import base64
import hashlib
import io
import shlex
import tarfile
from pathlib import Path
from typing import Any

SERVERS = Path(__file__).parents[3] / "servers"
CUSTOM, INCOMING = SERVERS / "custom.py", SERVERS / "incoming.py"
NOT_SENT = (".gitignore", "model.toml", "prompt.md")  # they aren't for the server, and space is short


def serving(catalog: dict[str, Any], name: str) -> str:
    """As Bash variables: the model's `source`, the `storages` to look in for copies, the `options` to add to
    its server's command, `files`, the folder with its Dockerfile, and `build`, which changes when they
    do. All in one text, to send to a rented machine."""
    entry = catalog["models"].get(name)
    if not entry or "serve" not in entry:
        own = ", ".join(n for n, model in catalog["models"].items() if "serve" in model)
        raise ValueError(f"nothing says how to serve {name!r} (it does for: {own})")
    folder = entry["folder"]
    if not (folder / "Dockerfile").is_file():
        raise ValueError(f"{name} needs a server: write {folder / 'Dockerfile'}")
    names = dict.fromkeys([name, entry.get("ids", {}).get("local", name)])  # `local` may use another
    options = ["--served-model-name", *names]
    if "context" in entry:
        options += ["--max-model-len", str(entry["context"]), "--enable-auto-tool-choice"]
    packed, build = io.BytesIO(), hashlib.sha256()
    if entry["serve"].get("server") == "container":  # this kind has the model in it
        build.update(f"{name} {entry['source']}".encode())
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:
        # A server of our own is in two halves: the model's, and the one they all share.
        shared = [CUSTOM] if (folder / "server.py").is_file() else []
        shared += [INCOMING] if "loras" in entry else []
        for file in sorted([*folder.iterdir(), *shared], key=lambda file: file.name):
            if file.is_file() and file.name not in NOT_SENT:
                tar.add(file, arcname=file.name)
                content = file.read_bytes()
                build.update(f"{file.name} {len(content)} ".encode() + content)
    storages = [
        f"{storage}\t{place['at']}\t{place.get('profile', '')}"
        for storage, place in catalog.get("storage", {}).items()
    ]
    return "\n".join(
        [
            f"source={shlex.quote(entry['source'])}",
            f"storages=({shlex.join(storages)})",
            f"options=({shlex.join(options)})",
            f"build={build.hexdigest()[:16]}",
            f"files={base64.b64encode(packed.getvalue()).decode()}",
        ]
    )
