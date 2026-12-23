"""`ai transcribe`: write down what's said in a recording, through the OpenAI transcription API."""

from pathlib import Path

from connect.catalog import Connection
from connect.files import ask

HOURS = 12  # a long recording can take as long as it plays


def transcribe(connection: Connection, recording: Path, language: str | None, subtitles: bool) -> str:
    """The words, or subtitles that say when each was said (SRT)."""
    body = connection.settings | {"model": connection.model_id, "file": recording}
    body["response_format"] = "srt" if subtitles else "text"
    if language:
        body["language"] = language
    text = ask(connection, "/audio/transcriptions", body, form=True, timeout=HOURS * 3600).decode()
    return "\n".join(line.strip() for line in text.strip().splitlines())
