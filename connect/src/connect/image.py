"""`ai image`: make a picture with an image model, through the OpenAI image API."""

import base64
import json
import random
import re
import struct
import urllib.error
import urllib.request
import zlib
from collections.abc import Iterator
from pathlib import Path

from connect.catalog import Connection


def make(
    connection: Connection, prompt: str, folder: Path, size: str, count: int, seed: int | None
) -> Iterator[Path]:
    """Each picture is a PNG that also holds everything that made it, to make it again."""
    folder.mkdir(parents=True, exist_ok=True)
    first = random.randrange(1_000_000) if seed is None else seed
    for number in range(count):
        yield _make_one(connection, prompt, folder, size, first + number)


def _make_one(connection: Connection, prompt: str, folder: Path, size: str, seed: int) -> Path:
    body = connection.settings | {
        "model": connection.model_id,
        "prompt": prompt,
        "size": size,
        "seed": seed,
    }
    request = urllib.request.Request(
        f"{connection.base_url}/images/generations",
        json.dumps(body | {"response_format": "b64_json"}).encode(),
        {"Content-Type": "application/json", "Authorization": f"Bearer {connection.api_key}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            png = base64.b64decode(json.load(response)["data"][0]["b64_json"])
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{connection.backend} refused: {error.read().decode()[:500]}") from None
    except OSError as error:  # including a tunnel to a machine whose model is still loading
        raise RuntimeError(f"nothing answers at {connection.base_url} yet ({error})") from None

    name = "-".join(re.findall(r"[a-z0-9]+", prompt.lower()))[:50].strip("-") or "image"
    path, copy = folder / f"{name}-{seed}.png", 1
    while path.exists():  # another size, say, or a long prompt that starts the same
        copy += 1
        path = folder / f"{name}-{seed}-{copy}.png"
    notes = {"prompt": prompt, "model": connection.model, "seed": str(seed), "size": size}
    path.write_bytes(_with_notes(png, notes | {"settings": json.dumps(connection.settings)}))
    return path


def _with_notes(png: bytes, notes: dict[str, str]) -> bytes:
    """Add text to a PNG. It goes after the header, which is always the first 33 bytes."""
    if not png.startswith(b"\x89PNG"):
        return png
    chunks = b""
    for key, text in notes.items():
        chunk = b"iTXt" + key.encode() + b"\0\0\0\0\0" + text.encode()
        chunks += struct.pack(">I", len(chunk) - 4) + chunk + struct.pack(">I", zlib.crc32(chunk))
    return png[:33] + chunks + png[33:]
