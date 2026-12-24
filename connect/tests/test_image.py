import base64
import io
import json
import struct
import urllib.request
import zlib
from pathlib import Path

import pytest

from connect import __main__ as cli
from connect.drill import connections
from connect.image import make
from connect.where import resolve

CATALOG = {
    "backends": {"ec2": {"base_url": "http://localhost:1/v1"}},
    "models": {
        "painter": {
            "makes": "images",
            "options": {"steps": {"usual": 9}},
            "hosted": {"ec2": {"id": "painter-v1"}},
        }
    },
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
    paths = list(
        make(resolve(CATALOG, "painter"), "A red fox, in snów!", tmp_path / "new", None, "512x512", 2, 7)
    )
    assert [p.name for p in paths] == ["a-red-fox-in-sn-w-7.png", "a-red-fox-in-sn-w-8.png"]
    again = make(resolve(CATALOG, "painter"), "A red fox, in snów!", tmp_path / "new", None, "9x9", 1, 7)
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
    assert notes == {"prompt": "A red fox, in snów!", "model": "painter"} | {
        "seed": "7",
        "size": "512x512",
        "settings": '{"steps": 9}',
    }


def test_each_model_has_a_folder_and_settings_can_be_changed(monkeypatch, tmp_path):
    made = []
    monkeypatch.setattr(cli, "_start_if_needed", lambda *_: None)
    monkeypatch.setattr(
        cli.image, "make", lambda connection, _, folder, *__: made.append((connection, folder)) or []
    )
    cli._image(CATALOG, None, None, ["x", "--set", "steps=4", "--set", "style=a=b"], tmp_path)
    cli._image(CATALOG, None, None, ["x", "--out", "here"], tmp_path)
    assert made[0][0].settings == {"steps": 4, "style": "a=b"}
    assert made[1][0].settings == {"steps": 9}  # only that one picture's
    assert [folder for _, folder in made] == [tmp_path / "painter", Path("here")]
    for mistake in ("steps", "seed=3"):
        with pytest.raises(ValueError, match="--set"):
            cli._image(CATALOG, None, None, ["x", "--set", mistake], tmp_path)


def test_a_server_that_isnt_there_is_said_plainly(tmp_path):
    with pytest.raises(RuntimeError, match="nothing answers"):
        list(make(resolve(CATALOG, "painter"), "x", tmp_path, None, "512x512", 1, None))


def test_the_drill_leaves_image_models_out():
    assert connections(CATALOG, None, None) == ([], [])
    assert "makes images" in connections(CATALOG, "painter", None)[1][0]


def test_a_picture_can_be_changed(monkeypatch, tmp_path):
    asked = []

    def urlopen(request, timeout):
        asked.append(request)
        return io.BytesIO(json.dumps({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(cli, "_start_if_needed", lambda *_: None)
    painter = CATALOG["models"]["painter"]
    models = {
        "painter": painter,
        "remixer": painter | {"does": ["new", "redraw"]},
        "editor": painter | {"does": ["change"], "hosted": {"ec2": {"id": "editor-v1"}}},
    }
    catalog = CATALOG | {"models": models}
    picture = tmp_path / "fox.png"
    picture.write_bytes(PNG)
    start = ["make it blue", "--from", str(picture)]
    assert cli._image(catalog, None, None, start, tmp_path)
    assert asked[0].selector == "/v1/images/edits"
    # The one made for it was chosen, and the server decides the size.
    assert b'name="model"\r\n\r\neditor-v1\r\n' in asked[0].data
    assert b"Content-Type: image/png\r\n\r\n" + PNG in asked[0].data
    assert b'name="size"' not in asked[0].data
    assert str(picture).encode() in next((tmp_path / "editor").glob("*.png")).read_bytes()

    cli._image(catalog, "remixer", None, [*start, "--size", "64x32"], tmp_path)
    assert b'name="size"\r\n\r\n64x32\r\n' in asked[1].data
    cli._image(catalog, None, None, ["a fox"], tmp_path)  # without a picture, as before
    assert (asked[2].selector, json.loads(asked[2].data)["size"]) == ("/v1/images/generations", "1024x1024")

    with pytest.raises(ValueError, match="painter can't start from a picture"):
        cli._image(catalog, "painter", None, start, tmp_path)
    with pytest.raises(ValueError, match="add --from"):
        cli._image(catalog, "editor", None, ["a fox"], tmp_path)
    with pytest.raises(ValueError, match="no picture"):
        cli._image(catalog, None, None, ["x", "--from", "nowhere.png"], tmp_path)
