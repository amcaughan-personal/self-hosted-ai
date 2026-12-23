"""`ai image`: make a picture with an image model, through the OpenAI image API."""

import base64
import json
import struct
import zlib
from collections.abc import Iterator
from pathlib import Path

from connect.catalog import Connection
from connect.files import ask, save, seeds


def make(
    connection: Connection, prompt: str, folder: Path, size: str, count: int, seed: int | None
) -> Iterator[Path]:
    """Each picture is a PNG that also holds everything that made it, to make it again."""
    body = connection.settings | {"model": connection.model_id, "prompt": prompt, "size": size}
    notes = {"prompt": prompt, "model": connection.model, "size": size}
    notes["settings"] = json.dumps(connection.settings)
    for number in seeds(seed, count):
        answer = ask(
            connection, "/images/generations", body | {"seed": number, "response_format": "b64_json"}
        )
        png = base64.b64decode(json.loads(answer)["data"][0]["b64_json"])
        yield save(_with_notes(png, notes | {"seed": str(number)}), folder, prompt, number, "png")


def _with_notes(png: bytes, notes: dict[str, str]) -> bytes:
    """Add text to a PNG. It goes after the header, which is always the first 33 bytes."""
    if not png.startswith(b"\x89PNG"):
        return png
    chunks = b""
    for key, text in notes.items():
        chunk = b"iTXt" + key.encode() + b"\0\0\0\0\0" + text.encode()
        chunks += struct.pack(">I", len(chunk) - 4) + chunk + struct.pack(">I", zlib.crc32(chunk))
    return png[:33] + chunks + png[33:]
