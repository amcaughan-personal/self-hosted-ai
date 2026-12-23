"""For a video model that doesn't take plain sentences: a text model writes its prompt for it."""

import base64
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image

from connect.catalog import Connection
from connect.files import ask


def write(
    writer: Connection, how: dict[str, Any], rules: str, idea: str, seconds: int, start: Path | None
) -> str:
    """The prompt for an idea. `how` is the video model's `writer`, which says what the text model is
    sent and what it answers with, and `rules` is what it's told."""
    values = {"prompt": idea, "seconds": seconds}
    request = json.dumps({name: values[value] for name, value in how["send"].items()}, ensure_ascii=False)
    content: list[dict[str, object]] = [{"type": "text", "text": request}]
    if start:
        picture = f"data:image/jpeg;base64,{base64.b64encode(_small(start)).decode()}"
        content.insert(0, {"type": "image_url", "image_url": {"url": picture}})
    messages = [{"role": "system", "content": rules}, {"role": "user", "content": content}]
    body = {"model": writer.model_id, "messages": messages, "temperature": 0.2, "max_tokens": 8000}
    said = ""
    for _ in range(3):  # models don't always keep to a format
        answer = json.loads(ask(writer, "/chat/completions", body))
        said = answer["choices"][0]["message"].get("content") or ""
        if plan := _plan(said, how["answer"]):
            return plan
        print("  That wasn't in the right format, so it's trying again.", file=sys.stderr)
    raise RuntimeError(f"{writer.model} didn't write a usable prompt. It said: {said[:300]!r}")


def _small(picture: Path) -> bytes:
    """A copy that's big enough to see what's in it: Bedrock refuses big requests."""
    copy, content = Image.open(picture).convert("RGB"), io.BytesIO()
    copy.thumbnail((1024, 1024))
    copy.save(content, "JPEG", quality=85)
    return content.getvalue()


def _plan(said: str, name: str) -> str:
    """The prompt in an answer, under this name, or nothing if it isn't there. It's JSON itself."""
    found = re.search(r"\{.*\}", re.sub(r"<think>.*?</think>", "", said, flags=re.DOTALL), re.DOTALL)
    try:
        plan = json.loads(found[0])[name] if found else None
        plan = json.loads(plan) if isinstance(plan, str) else plan
    except ValueError, KeyError:
        return ""
    return json.dumps(plan, ensure_ascii=False, separators=(",", ":")) if isinstance(plan, dict) else ""
