"""What `ai image`, `ai speech` and the like share: asking a server for a file, and saving it."""

import http.client
import json
import mimetypes
import random
import re
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from connect.catalog import Connection


def ask(
    connection: Connection,
    path: str,
    body: dict[str, Any] | None = None,
    form: bool = False,
    method: str | None = None,
    timeout: int = 600,  # seconds
) -> bytes:
    """Send a body as JSON or as a form, which can hold files, or just get what's there."""
    headers, data = {"Authorization": f"Bearer {connection.api_key}"}, None
    if form and body:
        headers["Content-Type"], data = _form(body)
    elif body:
        headers["Content-Type"], data = "application/json", json.dumps(body).encode()
    request = urllib.request.Request(f"{connection.base_url}{path}", data, headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{connection.backend} refused: {error.read().decode()[:500]}") from None
    except (OSError, http.client.HTTPException) as error:  # such as a tunnel to one that's still loading
        raise RuntimeError(f"nothing answers at {connection.base_url} yet ({error})") from None


def _form(fields: dict[str, Any]) -> tuple[str, bytes]:
    boundary = uuid.uuid4().hex
    parts = b""
    for name, value in fields.items():
        parts += f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'.encode()
        if isinstance(value, Path):
            kind = mimetypes.guess_type(value.name)[0] or "application/octet-stream"
            parts += f'; filename="upload{value.suffix}"\r\nContent-Type: {kind}'.encode()
            content = value.read_bytes()
        else:
            content = (value if isinstance(value, str) else json.dumps(value)).encode()
        parts += b"\r\n\r\n" + content + b"\r\n"
    return f"multipart/form-data; boundary={boundary}", parts + f"--{boundary}--\r\n".encode()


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
