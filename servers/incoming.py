"""Lets a vLLM server take files over the connection that `ai` already has, so that it's the same wherever
the server runs. `ai image --lora` sends LoRAs this way.

    PUT /v1/incoming/<folder>/<file>    keep this file. The answer is where it is on the server
    GET /v1/incoming/<folder>/<file>    the same answer if it's there, or 404

The connection can be slow. So for a file that's published, only a new beginning has to be sent, and this gets
the rest, with these in the request: `x-rest`, its address at Hugging Face; `x-skip`, how much of its own
beginning to leave out; and `x-sha256`, of the result. The answer is 502 if that doesn't work.

A Dockerfile adds it with `--middleware incoming.Incoming`. `ai serving` puts this file in the folder of a
model that has `loras`. Whoever can reach the server can send it files, so it must stay private.
"""

import asyncio
import hashlib
import os
import re
import shutil
import urllib.request
from pathlib import Path

FOLDER = Path("/tmp/incoming")
PUBLISHED = "https://huggingface.co/"
ADDRESS = re.compile(r"/v1/incoming/(\w[\w-]*)/(\w[\w.-]*)")


class Incoming:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        found = ADDRESS.fullmatch(scope.get("path", "")) if scope["type"] == "http" else None
        if not found or scope["method"] not in ("GET", "PUT"):
            await self.app(scope, receive, send)
            return
        file = FOLDER / found[1] / found[2]
        missing = 404
        if scope["method"] == "PUT":
            headers = {name.decode(): value.decode() for name, value in scope["headers"]}
            try:
                await keep(file, receive, headers)
            except (OSError, ValueError) as error:
                print(f"couldn't keep {file}: {error}", flush=True)
                missing = 502
        there = file.is_file()
        await send({"type": "http.response.start", "status": 200 if there else missing, "headers": []})
        await send({"type": "http.response.body", "body": str(file).encode() if there else b""})


async def keep(file, receive, headers):
    """Only a whole file gets its name, in case the connection breaks."""
    file.parent.mkdir(parents=True, exist_ok=True)
    part = file.with_name(f".{file.name}.{os.urandom(4).hex()}")
    try:
        with part.open("wb") as content:
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                content.write(message.get("body", b""))
                if not message.get("more_body"):
                    break
        if "x-rest" in headers:
            await asyncio.to_thread(finish, part, headers["x-rest"], headers["x-skip"], headers["x-sha256"])
        part.rename(file)
    finally:
        part.unlink(missing_ok=True)


def finish(part, address, skip, checksum):
    if not address.startswith(PUBLISHED):
        raise ValueError(f"{address} isn't at {PUBLISHED}")
    request = urllib.request.Request(address, headers={"Range": f"bytes={int(skip)}-"})
    with urllib.request.urlopen(request, timeout=60) as rest, part.open("ab") as content:
        shutil.copyfileobj(rest, content, 1 << 20)
    with part.open("rb") as content:
        if hashlib.file_digest(content, "sha256").hexdigest() != checksum:
            raise ValueError("it isn't the file that was expected")
