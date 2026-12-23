"""`ai video`: make a short video with a video model, through the OpenAI video API."""

import json
import struct
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from connect.catalog import Connection
from connect.files import ask, save, seeds


def make(
    connection: Connection, prompt: str, folder: Path, start: Path | None, count: int, seed: int | None
) -> Iterator[Path]:
    """Each one is an MP4 that also holds everything that made it, to make it again. `start` is a
    picture for it to begin from."""
    body = connection.settings | {"model": connection.model_id, "prompt": prompt}
    if start:
        body["input_reference"] = start
    notes = {"prompt": prompt, "from": start and str(start), "model": connection.model}
    notes["settings"] = connection.settings
    for number in seeds(seed, count):
        mp4 = _make_one(connection, body | {"seed": number})
        about = json.dumps(notes | {"seed": number}, ensure_ascii=False)
        yield save(_with_note(mp4, about), folder, prompt, number, "mp4")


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
