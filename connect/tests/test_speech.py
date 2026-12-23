import base64
import io
import json
import wave

import pytest

from connect import __main__ as cli
from connect import files
from connect.speech import make, seconds
from connect.where import resolve

CATALOG = {
    "backends": {"ec2": {"base_url": "http://localhost:1/v1"}},
    "models": {
        "writer": {"hosted": {"ec2": {"id": "w"}}},
        "talker": {
            "makes": "speech",
            "prompt": {"voice": "({voice}){text}"},
            "hosted": {"ec2": {"id": "talker-v1"}},
        },
        "other": {"makes": "speech", "hosted": {"ec2": {"id": "o"}}},
    },
}


@pytest.fixture
def asked(monkeypatch):
    sound = io.BytesIO()
    with wave.open(sound, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8000)
        wav.writeframes(bytes(32000))
    requests = []

    def urlopen(request, timeout):
        requests.append((request.full_url, json.loads(request.data)))
        return io.BytesIO(sound.getvalue())

    monkeypatch.setattr(files.urllib.request, "urlopen", urlopen)
    return requests


def test_speech_is_saved_with_what_made_it(asked, tmp_path):
    paths = list(make(resolve(CATALOG, "talker"), "Good mornïng.", tmp_path, "an old sailor", None, 2, 7))
    assert [p.name for p in paths] == ["good-morn-ng-7.wav", "good-morn-ng-8.wav"]
    url, body = asked[0]
    assert url.endswith("/v1/audio/speech")
    assert body == {"model": "talker-v1", "response_format": "wav", "seed": 7} | {
        "input": "(an old sailor)Good mornïng."
    }
    assert seconds(paths[0]) == 2  # it still plays
    content = paths[0].read_bytes()
    assert int.from_bytes(content[4:8], "little") == len(content) - 8
    note = json.loads(content.partition(b"ICMT")[2][4:].rstrip(b"\0"))
    assert (note["text"], note["voice"], note["seed"]) == ("Good mornïng.", "an old sailor", 7)


def test_a_voice_can_be_described_or_copied(asked, tmp_path):
    recording = tmp_path / "me.mp3"
    recording.write_bytes(b"sound")
    list(make(resolve(CATALOG, "other"), "Hi", tmp_path, "calm", recording, 1, 1))
    body = asked[0][1]
    assert (body["input"], body["instructions"]) == ("Hi", "calm")
    assert body["ref_audio"] == "data:audio/mpeg;base64," + base64.b64encode(b"sound").decode()


def test_the_command_checks_before_starting_anything(asked, monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(cli, "_start_if_needed", lambda *_: started.append(1))
    story = tmp_path / "story.txt"
    story.write_text("Once upon a time.\n")
    for mistake in ([], ["x", "--file", str(story)], ["x", "--like", "nowhere.wav"], ["--file", "nowhere"]):
        with pytest.raises((ValueError, OSError)):
            cli._speech(CATALOG, None, None, mistake, tmp_path)
    with pytest.raises(ValueError, match="doesn't make speech"):
        cli._speech(CATALOG, "writer", None, ["x"], tmp_path)
    assert not started
    assert cli._speech(CATALOG, None, None, ["--file", str(story)], tmp_path)
    assert asked[0][1]["input"] == "Once upon a time."
    assert list((tmp_path / "talker").glob("once-upon-a-time-*.wav"))


def test_a_long_text_is_spoken_in_pieces_by_one_voice(asked, tmp_path):
    sentences = [f'Sentence {n} is "about this long," as sentences go.' for n in range(20)]
    [path] = make(resolve(CATALOG, "talker"), "\n".join(sentences), tmp_path, "calm", None, 1, 3)
    bodies = [body for _, body in asked]
    said = " ".join(body["input"].removeprefix("(calm)") for body in bodies)
    assert said == " ".join(sentences)
    assert all(len(body["input"]) < 320 for body in bodies)
    assert "ref_audio" not in bodies[0]
    assert bodies[0]["input"].startswith("(calm)")
    assert len({body["ref_audio"] for body in bodies[1:]}) == 1
    assert seconds(path) == 2 * len(bodies)
