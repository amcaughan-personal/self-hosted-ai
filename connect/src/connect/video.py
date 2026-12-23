"""`ai video`: make a short video with a video model, through the OpenAI video API."""

import json
import math
import struct
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from connect.catalog import Connection
from connect.files import ask, save, seeds


def make(
    connection: Connection,
    prompt: str,
    folder: Path,
    start: Path | None,
    count: int,
    seed: int | None,
    plan: str | None = None,
) -> Iterator[Path]:
    """Each one is an MP4 that also holds everything that made it, to make it again. `start` is a
    picture for it to begin from, and `plan` is what to send instead of the prompt."""
    body = connection.settings | {"model": connection.model_id, "prompt": plan or prompt}
    if start:
        body["input_reference"] = start
    notes = {"prompt": prompt, "from": start and str(start), "model": connection.model}
    notes |= {"plan": plan} if plan else {}
    notes["settings"] = connection.settings
    for number in seeds(seed, count):
        mp4 = _make_one(connection, body | {"seed": number})
        about = json.dumps(notes | {"seed": number}, ensure_ascii=False)
        yield save(_with_note(mp4, about), folder, prompt, number, "mp4")


def size_like(picture: Path, size: str) -> str:
    """The picture's proportions, with about as many pixels as `size`. Models want multiples of 32."""
    shape = _shape(picture.read_bytes())
    if not shape:
        return size
    width, height = map(int, size.split("x"))
    scale = math.sqrt(width * height / (shape[0] * shape[1]))
    return "x".join(str(max(1, round(side * scale / 32)) * 32) for side in shape)


def _shape(picture: bytes) -> tuple[int, int] | None:
    """The width and height in a PNG or JPEG, or nothing if it's something else."""
    if picture.startswith(b"\x89PNG") and len(picture) >= 24:
        width, height = struct.unpack(">II", picture[16:24])
        return (width, height) if width and height else None
    at = 2 if picture.startswith(b"\xff\xd8") else len(picture)
    while at + 9 <= len(picture):  # a JPEG is a list of parts, one of which starts with its size
        _, kind, length, _, height, width = struct.unpack(">BBHBHH", picture[at : at + 9])
        if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
            return (width, height) if width and height else None
        at += 2 + length
    return None


def _make_one(connection: Connection, body: dict[str, Any]) -> bytes:
    """It takes minutes, so the server works on it by itself, and this checks until it's done."""
    job = json.loads(ask(connection, "/videos", body, form=True))
    place, missed = f"/videos/{job['id']}", 0
    try:
        while job["status"] in ("queued", "in_progress"):
            time.sleep(5)
            try:
                job, missed = json.loads(ask(connection, place)), 0
            except RuntimeError:  # the connection can drop for a moment without the video being lost
                missed += 1
                if missed == 12:
                    raise
    except KeyboardInterrupt:
        ask(connection, place, method="DELETE")  # or the GPU carries on with it
        raise
    if job["status"] != "completed":
        raise RuntimeError(f"{connection.backend} couldn't make it: {job.get('error')}")
    return ask(connection, f"{place}/content")


def _with_note(mp4: bytes, text: str) -> bytes:
    """Add text to an MP4, as a last part that players skip."""
    if mp4[4:8] != b"ftyp":
        return mp4
    return mp4 + struct.pack(">I", len(text.encode()) + 8) + b"free" + text.encode()
