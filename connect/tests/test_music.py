"""`ai music`, with a pretend server."""

import json

import pytest
from pretend import Server

from connect import __main__ as cli
from connect.actions import choose


@pytest.fixture
def music(monkeypatch, tmp_path):
    """Runs it, and gives the files and what the server was sent."""
    server = Server(lambda: "tune", loading=0)
    models = {"tune": {"makes": "music", "does": ["new", "song"], "hosted": {"home": {"id": "tune"}}}}
    models["tune"]["options"] = {"seconds": {"usual": 60}, "bpm": {"usual": 90}, "beats": {"values": ["3"]}}
    catalog = {"backends": {"home": {"base_url": server.address}}, "models": models}

    def run(*arguments):
        made = cli._music(catalog, None, None, list(arguments), tmp_path)
        return made, [(path, json.loads(sent)) for _, path, sent in server.asked]

    yield run
    server.close()


def test_a_tune_is_saved_with_what_made_it(music):
    [first, second], [(path, sent), _] = music("Slow jazz", "--count", "2", "--seed", "7", "--set", "bpm=70")
    assert (first.parent.name, first.name, second.name) == ("tune", "slow-jazz-7.wav", "slow-jazz-8.wav")
    assert path == "/audio/speech"
    expected = {"model": "tune", "input": "Slow jazz", "response_format": "wav"}
    assert sent == expected | {"seconds": 60, "bpm": 70, "seed": 7}
    assert b'"prompt": "Slow jazz"' in first.read_bytes()


def test_each_option_of_a_model_is_one_of_the_command_too(music, capsys):
    _, [(_, sent)] = music("jazz", "--bpm", "70", "--beats", "4", "--set", "swing=0.5")
    assert (sent["bpm"], sent["beats"], sent["swing"]) == (70, "4", 0.5)  # this one is text
    said = capsys.readouterr().err
    assert "tune doesn't list swing for this" in said and "bpm" not in said


def test_a_song_sends_the_words_in_a_file(music, tmp_path):
    (tmp_path / "words.txt").write_text("[verse]\nThe kettle is on\n")
    _, [(_, sent)] = music("folk", "--lyrics", str(tmp_path / "words.txt"), "--seconds", "30")
    assert (sent["lyrics"], sent["seconds"]) == ("[verse]\nThe kettle is on", 30)
    with pytest.raises(ValueError, match="no lyrics at"):
        music("folk", "--lyrics", str(tmp_path / "none.txt"))


def test_a_model_that_only_sings_says_what_it_needs():
    catalog = {"backends": {}, "models": {"singer": {"makes": "music", "does": ["song"]}}}
    with pytest.raises(ValueError, match="has to start from lyrics: add --lyrics"):
        choose(catalog, "music", "singer", None)
