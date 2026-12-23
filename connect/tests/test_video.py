import base64
import io
import json
import re
import struct
from email import message_from_bytes
from pathlib import Path

import pytest
import yaml
from folders import write
from PIL import Image

from connect import __main__ as cli
from connect import files, video
from connect.catalog import load_catalog
from connect.where import resolve

CATALOG = {
    "backends": {"ec2": {"base_url": "http://localhost:1/v1"}},
    "models": {
        "director": {
            "makes": "video",
            "settings": {"size": "9x9", "seconds": 5, "flow": 5.0},
            "ids": {"ec2": "d1"},
            "does": ["new", "animate"],
        },
        "writer": {"makes": "video", "ids": {"ec2": "w1"}},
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
    assert cli._video(CATALOG, None, None, arguments, tmp_path)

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


def png(width, height):
    return b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", width, height)


def jpeg(width, height):
    about = b"\xff\xe0" + struct.pack(">H", 6) + b"JFIF"
    return b"\xff\xd8" + about + b"\xff\xc0" + struct.pack(">HBHH", 11, 8, height, width)


@pytest.mark.parametrize(
    ("content", "size"),
    [
        (png(1024, 1024), "960x960"),
        (png(720, 1280), "704x1280"),
        (jpeg(4000, 3000), "1088x832"),
        (b"something else", "1280x704"),
    ],
)
def test_a_video_takes_the_shape_of_its_picture(tmp_path, content, size):
    picture = tmp_path / "picture"
    picture.write_bytes(content)
    assert video.size_like(picture, "1280x704") == size


def test_a_size_that_was_asked_for_wins_over_the_picture(server, tmp_path):
    asked, replies = server
    picture = tmp_path / "square.png"
    picture.write_bytes(png(500, 500))
    for extra, size in (([], b"32x32"), (["--size", "64x32"], b"64x32")):
        replies += [job("completed"), MP4]
        cli._video(CATALOG, None, None, ["x", "--from", str(picture), *extra], tmp_path)
        assert fields(asked[-2])["size"] == size


def test_a_model_that_cannot_start_from_a_picture_says_so(tmp_path):
    picture = tmp_path / "fox.png"
    picture.touch()
    with pytest.raises(ValueError, match="writer can't start from a picture .*director"):
        cli._video(CATALOG, "writer", None, ["x", "--from", str(picture)], tmp_path)


def test_a_picture_goes_to_a_model_that_can_use_it(server, tmp_path):
    asked, replies = server
    replies += [job("completed"), MP4]
    models = dict(reversed(CATALOG["models"].items()))  # the first one can't
    picture = tmp_path / "fox.png"
    picture.touch()
    cli._video(CATALOG | {"models": models}, None, None, ["x", "--from", str(picture)], tmp_path)
    assert fields(asked[0])["model"] == b"d1"


# As models/README.md explains it, so that what it says works.
README = (Path(__file__).parents[2] / "models/README.md").read_text()
EXAMPLE = yaml.safe_load(re.search(r"^  ```yaml\n(  writer:.*?)^  ```", README, re.DOTALL | re.MULTILINE)[1])


def test_the_example_of_a_writer_has_only_words_for_keys():
    assert set(EXAMPLE["writer"]) == {
        "model",
        "backend",
        "rules",
        "send",
        "answer",
    }  # YAML reads `on` as true


PLANNED = CATALOG | {
    "models": {
        "talker": {"ids": {"ec2": "t1"}},
        "planner": CATALOG["models"]["director"]
        | {
            "ids": {"ec2": "p1"},
            "writer": EXAMPLE["writer"] | {"model": "talker", "backend": "ec2"},
            "settings": {"seconds": 5, "fps": 24, "num_frames": 121},
        },
    }
}


def says(text):
    return {"choices": [{"message": {"content": text}}]}


def with_rules(folder):
    write(folder, PLANNED)
    (folder / "models/planner/prompt.md").write_text("the rules")
    return load_catalog(folder)


@pytest.mark.parametrize("inner", [json.dumps({"events": [1]}), {"events": [1]}])
def test_a_text_model_writes_the_prompt(server, tmp_path, inner):
    asked, replies = server
    picture = tmp_path / "fox.png"
    Image.new("RGBA", (3000, 1500)).save(picture)
    answer = f"<think>{{</think>```json\n{json.dumps({'refined_prompt': inner})}\n```"
    replies += [says("I'd rather not"), says(answer), job("completed"), MP4]
    arguments = ["a fox", "--from", str(picture), "--seconds", "3", "--seed", "7"]
    assert cli._video(with_rules(tmp_path), None, None, arguments, tmp_path)

    sent = json.loads(asked[1].data)
    assert (sent["model"], sent["messages"][0]["content"]) == ("t1", "the rules")
    image, text = sent["messages"][1]["content"]
    kind, seen = image["image_url"]["url"].split(",")
    assert kind == "data:image/jpeg;base64"
    assert Image.open(io.BytesIO(base64.b64decode(seen))).size == (1024, 512)
    assert json.loads(text["text"]) == {"original_prompt": "a fox", "duration_sec": 3}
    assert fields(asked[2])["prompt"] == b'{"events":[1]}'
    assert fields(asked[2])["num_frames"] == b"73"
    note = json.loads((tmp_path / "planner/a-fox-7.mp4").read_bytes()[len(MP4) + 8 :])
    assert (note["prompt"], note["plan"]) == ("a fox", '{"events":[1]}')


def test_a_text_model_that_wont_write_it_stops_before_renting(server, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "_start_if_needed", lambda *_: pytest.fail("rented"))
    server[1].extend([says("I can't help with that")] * 3)
    with pytest.raises(RuntimeError, match="talker didn't write .*can't help"):
        cli._video(with_rules(tmp_path), None, None, ["a fox"], tmp_path)


def test_a_plan_thats_ready_is_used_as_it_is_and_kept_when_renting(server, tmp_path, monkeypatch):
    asked, replies = server
    started = []
    monkeypatch.setattr(cli, "_start_if_needed", lambda *given: started.append(given[2]))
    replies += [says(json.dumps({"refined_prompt": {"events": [1]}})), job("completed"), MP4]
    cli._video(with_rules(tmp_path), None, None, ["a fox"], tmp_path)
    assert started == [["video", "a fox", "--plan", '{"events":[1]}']]
    replies += [job("completed"), MP4]
    cli._video(with_rules(tmp_path), None, None, started[0][1:], tmp_path)
    assert fields(asked[-2])["prompt"] == b'{"events":[1]}'
