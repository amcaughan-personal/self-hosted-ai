"""`ai look`: ask about a picture. Any text model whose model.toml says that it `sees` can answer."""

import base64
import io
import json
from pathlib import Path
from typing import Any

from PIL import Image

from connect.catalog import Connection
from connect.files import ask
from connect.where import places, running

QUESTION = "Describe this picture in a few sentences."


def seers(catalog: dict[str, Any]) -> list[str]:
    """The models that can look at a picture."""
    return [name for name, model in catalog["models"].items() if model.get("sees")]


def choose(catalog: dict[str, Any], model: str | None, backend: str | None) -> tuple[str, str | None]:
    """The model asked for, or else one that's running, or else one on this computer, so that the
    picture stays here."""
    able = seers(catalog)
    if model:
        if model in catalog["models"] and model not in able:
            raise ValueError(f"{model} can't look at pictures (these can: {', '.join(able) or 'none here'})")
        return model, backend
    if found := next((each for each in running(catalog, backend) if each[0] in able), None):
        return found
    on = [(name, place) for name in able for place in places(catalog, name) if backend in (None, place)]
    if not on:
        raise ValueError("no model here can look at pictures" + (f" on {backend}" if backend else ""))
    return next((each for each in on if each[1] == "local"), on[0])


def look(connection: Connection, picture: Path, question: str) -> str:
    content = [
        {"type": "image_url", "image_url": {"url": shown(picture)}},
        {"type": "text", "text": question},
    ]
    body = {"max_tokens": 4000, **connection.settings, "model": connection.model_id}
    body["messages"] = [{"role": "user", "content": content}]
    choice = json.loads(ask(connection, "/chat/completions", body))["choices"][0]
    if not (said := (choice["message"].get("content") or "").strip()):
        raise RuntimeError(f"{connection.model} gave no answer ({choice.get('finish_reason')})")
    return said


def shown(picture: Path) -> str:
    """A picture as a request holds it: a copy that's big enough to see what's in it. Bedrock refuses
    big requests."""
    copy, content = Image.open(picture).convert("RGB"), io.BytesIO()
    copy.thumbnail((1024, 1024))
    copy.save(content, "JPEG", quality=85)
    return f"data:image/jpeg;base64,{base64.b64encode(content.getvalue()).decode()}"
