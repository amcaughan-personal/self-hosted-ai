import base64
import io
import json
import struct
import urllib.request
import zlib

import pytest

from connect.catalog import resolve
from connect.drill import connections
from connect.image import make

CATALOG = {
    "backends": {"gpu": {"base_url": "http://localhost:1/v1"}},
    "models": {"painter": {"makes": "images", "settings": {"steps": 9}, "ids": {"gpu": "painter-v1"}}},
}


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (
    b"\x89PNG\r\n\x1a\n"
    + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
    + chunk(b"IDAT", zlib.compress(b"\0\0"))
    + chunk(b"IEND", b"")
)


def test_pictures_are_saved_with_what_made_them(monkeypatch, tmp_path):
    asked = []

    def urlopen(request, timeout):
        asked.append(json.loads(request.data))
        return io.BytesIO(json.dumps({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    paths = make(resolve(CATALOG, "painter"), "A red fox, in snów!", tmp_path / "new", "512x512", 2, 7)
    assert [p.name for p in paths] == ["a-red-fox-in-sn-w-7.png", "a-red-fox-in-sn-w-8.png"]
    again = make(resolve(CATALOG, "painter"), "A red fox, in snów!", tmp_path / "new", "9x9", 1, 7)
    assert [p.name for p in again] == ["a-red-fox-in-sn-w-7-2.png"]  # nothing is overwritten
    assert asked[0] | {"seed": 7, "size": "512x512", "model": "painter-v1", "steps": 9} == asked[0]

    content, notes, at = paths[0].read_bytes(), {}, 8
    while at < len(content):  # every part of the file must still be valid
        size = struct.unpack(">I", content[at : at + 4])[0]
        part = content[at + 4 : at + 8 + size]
        assert struct.unpack(">I", content[at + 8 + size : at + 12 + size])[0] == zlib.crc32(part)
        if part.startswith(b"iTXt"):
            key, _, rest = part[4:].partition(b"\0")
            notes[key.decode()] = rest[4:].decode()
        at += 12 + size
    assert notes == {"prompt": "A red fox, in snów!", "model": "painter", "seed": "7"}


def test_a_server_that_isnt_there_is_said_plainly(tmp_path):
    with pytest.raises(RuntimeError, match="nothing answers"):
        make(resolve(CATALOG, "painter"), "x", tmp_path, "512x512", 1, None)


def test_the_drill_leaves_image_models_out():
    assert connections(CATALOG, None, None) == ([], [])
    assert "makes images" in connections(CATALOG, "painter", None)[1][0]
