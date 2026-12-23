"""`ai speech`: read text aloud with a speech model, through the OpenAI speech API."""

import base64
import io
import json
import mimetypes
import re
import struct
import wave
from collections.abc import Iterator
from pathlib import Path

from connect.catalog import Connection
from connect.files import ask, save, seeds

PIECE = 300  # letters. Given a long text at once, a model skips and repeats parts of it


def make(
    connection: Connection,
    text: str,
    folder: Path,
    voice: str | None,
    like: Path | None,
    count: int,
    seed: int | None,
) -> Iterator[Path]:
    """Each one is a WAV that also holds everything that made it, to make it again. `voice`
    describes the voice in words; `like` is a recording of one to copy."""
    notes = {"text": text, "voice": voice, "like": like and str(like), "model": connection.model}
    notes["settings"] = connection.settings
    copy = None
    if like:
        copy = _as_url(like.read_bytes(), mimetypes.guess_type(like.name)[0] or "audio/wav")
    for number in seeds(seed, count):
        first, *rest = pieces(text)
        spoken = [_say(connection, first, number, voice, copy)]
        # The rest copy the first one's voice, or each piece would sound like someone else.
        same = copy or _as_url(_start_of(spoken[0]), "audio/wav")
        spoken += [_say(connection, piece, number, voice if like else None, same) for piece in rest]
        about = json.dumps(notes | {"seed": number}, ensure_ascii=False)
        yield save(_with_note(_joined(spoken), about), folder, text, number, "wav")


def _say(connection: Connection, text: str, seed: int, voice: str | None, copy: str | None) -> bytes:
    body = connection.settings | {"model": connection.model_id, "input": text, "seed": seed}
    if voice and connection.voice:
        body["input"] = connection.voice.format(voice=voice, text=text)
    elif voice:
        body["instructions"] = voice
    if copy:
        body["ref_audio"] = copy
    return ask(connection, "/audio/speech", body | {"response_format": "wav"})


def _as_url(sound: bytes, kind: str) -> str:
    return f"data:{kind};base64,{base64.b64encode(sound).decode()}"


def pieces(text: str) -> list[str]:
    """The text in pieces of whole sentences, each as long as PIECE allows."""
    parts = [""]
    for sentence in re.split(r"(?<=[.!?…])\s+|(?<=[.!?…][\"'”’)])\s+|(?<=[。！？])|\s*\n\s*", text.strip()):
        if parts[-1] and len(parts[-1]) + len(sentence) >= PIECE:
            parts.append("")
        parts[-1] = f"{parts[-1]} {sentence}".strip()
    return parts


def _start_of(wav: bytes) -> bytes:
    """Its first 6 seconds: enough to copy a voice from, and quick to send with every piece."""
    start = io.BytesIO()
    with wave.open(io.BytesIO(wav)) as whole, wave.open(start, "wb") as out:
        out.setparams(whole.getparams())
        out.writeframes(whole.readframes(6 * whole.getframerate()))
    return start.getvalue()


def _joined(wavs: list[bytes]) -> bytes:
    if len(wavs) == 1:
        return wavs[0]
    whole = io.BytesIO()
    with wave.open(whole, "wb") as out:
        for number, wav in enumerate(wavs):
            with wave.open(io.BytesIO(wav)) as piece:
                if not number:
                    out.setparams(piece.getparams())
                out.writeframes(piece.readframes(piece.getnframes()))
    return whole.getvalue()


def seconds(path: Path) -> float:
    """How long a WAV plays for."""
    with wave.open(str(path)) as wav:
        return wav.getnframes() / wav.getframerate()


def _with_note(wav: bytes, text: str) -> bytes:
    """Add a comment to a WAV, as its last part."""
    if wav[:4] != b"RIFF":
        return wav
    comment = text.encode() + b"\0"
    comment += b"\0" * (len(comment) % 2)  # parts have an even length
    info = b"INFOICMT" + struct.pack("<I", len(comment)) + comment
    whole = wav[8:] + b"\0" * (len(wav) % 2) + b"LIST" + struct.pack("<I", len(info)) + info
    return b"RIFF" + struct.pack("<I", len(whole)) + whole
