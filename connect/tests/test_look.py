"""`ai look`, with a pretend server."""

import base64
import io
import json

import pytest
from PIL import Image

from connect import __main__ as cli
from connect import files, look

BACKENDS = {"local": {"base_url": "http://localhost:1/v1"}, "far": {"base_url": "http://far/v1"}}
CATALOG = {
    "backends": BACKENDS,
    "models": {
        "blind": {"ids": {"local": "b"}},
        "big": {"sees": True, "ids": {"far": "b1"}},
        "small": {"sees": True, "ids": {"local": "s1"}, "settings": {"reasoning_effort": "none"}},
    },
}


@pytest.fixture
def ask(monkeypatch, tmp_path, capsys):
    """Runs it, and gives what the server was sent and what was printed."""
    asked = []
    monkeypatch.setattr(look, "running", lambda *_: iter([]))
    monkeypatch.setattr(cli, "_start_if_needed", lambda *_: None)
    Image.new("RGBA", (3000, 1500), "red").save(tmp_path / "photo.png")

    def run(*arguments, model=None, backend=None, answer="A red one.", picture="photo.png"):
        def urlopen(request, timeout):
            asked.append((request.full_url, json.loads(request.data)))
            choice = {"message": {"content": answer}, "finish_reason": "length"}
            return io.BytesIO(json.dumps({"choices": [choice]}).encode())

        monkeypatch.setattr(files.urllib.request, "urlopen", urlopen)
        cli._look(CATALOG, model, backend, [str(tmp_path / picture), *arguments], tmp_path)
        return asked[-1], capsys.readouterr().out

    return run


def test_the_question_and_a_smaller_copy_are_sent_to_this_computers_model(ask):
    (url, sent), printed = ask("what colour?")
    assert printed == "A red one.\n"
    assert url == "http://localhost:1/v1/chat/completions"
    assert (sent["model"], sent["reasoning_effort"]) == ("s1", "none")
    picture, question = sent["messages"][0]["content"]
    assert question["text"] == "what colour?"
    content = base64.b64decode(picture["image_url"]["url"].removeprefix("data:image/jpeg;base64,"))
    assert Image.open(io.BytesIO(content)).size == (1024, 512)


def test_without_a_question_it_describes_the_picture(ask):
    assert ask()[0][1]["messages"][0]["content"][1]["text"] == look.QUESTION


def test_which_model_looks(ask, monkeypatch):
    assert ask(backend="far")[0][1]["model"] == "b1"
    assert ask(model="big")[0][1]["model"] == "b1"
    monkeypatch.setattr(look, "running", lambda *_: iter([("blind", "local"), ("big", "far")]))
    assert ask()[0][1]["model"] == "b1"  # the one that's running, if it sees
    with pytest.raises(ValueError, match="blind can't look at pictures .these can: big, small"):
        ask(model="blind")


def test_what_can_go_wrong(ask):
    with pytest.raises(ValueError, match="no picture at"):
        ask(picture="none.png")
    with pytest.raises(RuntimeError, match=r"small gave no answer \(length\)"):
        ask(answer=None)
