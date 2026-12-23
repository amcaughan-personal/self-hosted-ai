import io
import json
import struct
from email import message_from_bytes

import pytest

from connect import __main__ as cli
from connect import files, video
from connect.catalog import resolve

CATALOG = {
    "backends": {"ec2": {"base_url": "http://localhost:1/v1"}},
    "models": {
        "director": {
            "makes": "video",
            "settings": {"size": "9x9", "seconds": 5, "flow": 5.0},
            "ids": {"ec2": "d1"},
        }
    },
}
MP4 = struct.pack(">I", 12) + b"ftypisom"


@pytest.fixture
def server(monkeypatch):
    """Answers each request with the next of `replies`: an error, or what it says."""
    asked, replies = [], []

    def urlopen(request, timeout):
        asked.append(request)
        reply = replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return io.BytesIO(reply if isinstance(reply, bytes) else json.dumps(reply).encode())

    monkeypatch.setattr(files.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(video.time, "sleep", lambda _: None)
    monkeypatch.setattr(cli, "_start_if_needed", lambda *_: None)
    return asked, replies


def job(status, **more):
    return {"id": "v1", "status": status} | more


def fields(request):
    head = f"Content-Type: {request.get_header('Content-type')}\r\n\r\n".encode()
    parts = message_from_bytes(head + request.data).get_payload()
    name = "content-disposition"
    return {part.get_param("name", header=name): part.get_payload(decode=True) for part in parts}


def test_a_video_is_asked_for_waited_for_and_saved(server, tmp_path):
    asked, replies = server
    picture = tmp_path / "fox.png"
    picture.write_bytes(b"\x89PNG\r\n\x00")
    # The connection drops once while it waits.
    replies += [job("queued"), job("in_progress"), OSError("dropped"), job("completed"), MP4]
    arguments = ["A föx runs", "--from", str(picture), "--seconds", "3", "--seed", "7"]
    assert cli._video(CATALOG, None, None, arguments, tmp_path) == 0

    sent = fields(asked[0])
    assert sent == {
        "model": b"d1",
        "prompt": "A föx runs".encode(),
        "size": b"9x9",
        "seconds": b"3",
        "flow": b"5.0",
        "seed": b"7",
        "input_reference": picture.read_bytes(),
    }
    assert [request.selector for request in asked[1:]] == ["/v1/videos/v1"] * 3 + ["/v1/videos/v1/content"]

    content = (tmp_path / "director/a-f-x-runs-7.mp4").read_bytes()
    assert content.startswith(MP4)
    note = content[len(MP4) :]
    assert (struct.unpack(">I", note[:4])[0], note[4:8]) == (len(note), b"free")
    about = json.loads(note[8:])
    assert (about["prompt"], about["seed"], about["settings"]["seconds"]) == ("A föx runs", 7, 3)


def test_a_failed_video_says_why(server, tmp_path):
    server[1].extend([job("queued"), job("failed", error={"message": "out of memory"})])
    with pytest.raises(RuntimeError, match="out of memory"):
        list(video.make(resolve(CATALOG, "director"), "x", tmp_path, None, 1, 1))


def test_stopping_it_frees_the_gpu(server, tmp_path):
    asked, replies = server
    replies += [job("queued"), KeyboardInterrupt(), {}]
    with pytest.raises(KeyboardInterrupt):
        list(video.make(resolve(CATALOG, "director"), "x", tmp_path, None, 1, 1))
    assert (asked[-1].get_method(), asked[-1].selector) == ("DELETE", "/v1/videos/v1")


def test_a_missing_picture_is_noticed_before_starting_anything(server, tmp_path):
    with pytest.raises(ValueError, match="no picture"):
        cli._video(CATALOG, None, None, ["x", "--from", "nowhere.png"], tmp_path)
