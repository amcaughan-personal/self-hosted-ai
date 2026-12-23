"""What `ai image` and `ai speech` share: asking a server for a file, and saving it."""

import json
import random
import re
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from connect.catalog import Connection


def ask(connection: Connection, path: str, body: dict[str, Any]) -> bytes:
    request = urllib.request.Request(
        f"{connection.base_url}{path}",
        json.dumps(body).encode(),
        {"Content-Type": "application/json", "Authorization": f"Bearer {connection.api_key}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{connection.backend} refused: {error.read().decode()[:500]}") from None
    except OSError as error:  # including a tunnel to a machine whose model is still loading
        raise RuntimeError(f"nothing answers at {connection.base_url} yet ({error})") from None


def seeds(first: int | None, count: int) -> Iterator[int]:
    first = random.randrange(1_000_000) if first is None else first
    yield from range(first, first + count)


def save(content: bytes, folder: Path, prompt: str, seed: int, kind: str) -> Path:
    """Save it as <the prompt's first words>-<seed>.<kind>, without replacing another file."""
    folder.mkdir(parents=True, exist_ok=True)
    name = "-".join(re.findall(r"[a-z0-9]+", prompt.lower()))[:50].strip("-") or kind
    path, copy = folder / f"{name}-{seed}.{kind}", 1
    while path.exists():  # another size, say, or a long prompt that starts the same
        copy += 1
        path = folder / f"{name}-{seed}-{copy}.{kind}"
    path.write_bytes(content)
    return path
