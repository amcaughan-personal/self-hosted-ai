"""`ai music`: make music with a model that takes a description, through the OpenAI speech API."""

import json
from collections.abc import Iterator
from pathlib import Path

from connect.catalog import Connection
from connect.files import ask, save, seeds
from connect.speech import with_note


def make(
    connection: Connection, prompt: str, folder: Path, lyrics: str | None, count: int, seed: int | None
) -> Iterator[Path]:
    """Each one is a WAV that also holds everything that made it, to make it again."""
    notes = {"prompt": prompt, "lyrics": lyrics, "model": connection.model, "settings": connection.settings}
    body = connection.settings | {"model": connection.model_id, "input": prompt, "response_format": "wav"}
    if lyrics:
        body["lyrics"] = lyrics
    for number in seeds(seed, count):
        made = ask(connection, "/audio/speech", body | {"seed": number})
        about = json.dumps(notes | {"seed": number}, ensure_ascii=False)
        yield save(with_note(made, about), folder, prompt, number, "wav")
