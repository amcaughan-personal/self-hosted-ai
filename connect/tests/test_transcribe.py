"""`ai transcribe`, with a pretend server."""

import io

import pytest

from connect import __main__ as cli
from connect import files

CATALOG = {
    "backends": {"local": {"base_url": "http://localhost:1/v1"}},
    "models": {
        "writer": {"ids": {"local": "w"}},
        "listener": {"makes": "transcripts", "ids": {"local": "l1"}},
    },
}


@pytest.fixture
def transcribe(monkeypatch, tmp_path, capsys):
    """Runs it, and gives what the server was sent and what was printed."""
    asked = []

    def urlopen(request, timeout):
        asked.append((request.full_url, request.data.decode(), timeout))
        return io.BytesIO(b" Good morning.\n The kettle is on.\n")

    monkeypatch.setattr(files.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(cli, "_start_if_needed", lambda *_: None)
    (tmp_path / "talk.mp3").write_bytes(b"sound")

    def run(*arguments):
        cli._transcribe(CATALOG, None, None, [str(tmp_path / "talk.mp3"), *arguments], tmp_path)
        return asked[-1], capsys.readouterr().out

    return run


def test_only_the_words_are_printed(transcribe):
    (url, sent, seconds), printed = transcribe()
    assert printed == "Good morning.\nThe kettle is on.\n"
    assert url == "http://localhost:1/v1/audio/transcriptions"
    assert 'name="model"\r\n\r\nl1\r\n' in sent
    assert 'name="response_format"\r\n\r\ntext\r\n' in sent
    assert 'filename="upload.mp3"' in sent and "sound" in sent
    assert "language" not in sent
    assert seconds > 3600  # a long recording takes long


def test_subtitles_and_a_language_can_be_asked_for(transcribe):
    (_, sent, _), _ = transcribe("--subtitles", "--language", "de")
    assert "srt" in sent and 'name="language"\r\n\r\nde\r\n' in sent


def test_a_missing_recording_is_said_before_anything_starts(tmp_path):
    with pytest.raises(ValueError, match="there's no recording at"):
        cli._transcribe(CATALOG, None, None, [str(tmp_path / "nothing.mp3")], tmp_path)


def test_the_menu_offers_it(monkeypatch, tmp_path):
    monkeypatch.setattr(cli.menu, "running", lambda _: [("listener", "local")])
    monkeypatch.setattr(cli.menu.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(cli.menu.sys.stderr, "isatty", lambda: True, raising=False)
    shown = []
    monkeypatch.setattr(cli.menu, "pick", lambda _, titles, at: shown.extend(titles))
    assert cli.menu.choose(CATALOG, tmp_path) == []
    reading = "Write down what's said in a recording"
    assert shown == ["Chat or code, in this folder", reading, "Carry on with listener, running on local"]
