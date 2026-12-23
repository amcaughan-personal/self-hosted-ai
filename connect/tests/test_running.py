"""Without --model, a command goes to what's running."""

import os

import pytest

from connect import __main__ as cli

RUNNING = cli._running  # conftest.py replaces it
SERVE = {"source": "a/b@c", "serve": {"gpu_memory": 999}}
CATALOG = {
    "backends": {
        "ec2": {"base_url": "ec2"},
        "local": {"base_url": "local"},
        "hosted": {"base_url": "x"},
    },
    "models": {
        "usual": SERVE | {"makes": "images"},
        "editor": SERVE | {"makes": "images", "from_picture": "only"},
        "other": SERVE | {"makes": "images", "from_picture": True},
        "talker": {"ids": {"local": "talker:small", "hosted": "t"}},
    },
}


@pytest.fixture
def running(monkeypatch):
    """What answers at each address, and what's on the rented machine."""
    here = {"rented": None}
    monkeypatch.setattr(cli, "_running", RUNNING)
    monkeypatch.setattr(cli, "served", lambda address: here.get(address, []))
    monkeypatch.setattr(cli.ec2, "running", lambda: here["rented"])
    return here


def test_the_default_is_used_when_nothing_suitable_runs(running, tmp_path):
    picture = tmp_path / "x.png"
    picture.touch()
    assert cli._choose(CATALOG, "images", None, None) == ("usual", None)
    assert cli._choose(CATALOG, "images", None, None, picture) == ("editor", None)
    running["local"] = ["talker:small"]
    assert cli._choose(CATALOG, "images", None, None) == ("usual", None)


def test_what_runs_is_used_if_it_can_do_it(running, tmp_path):
    picture = tmp_path / "x.png"
    picture.touch()
    running["rented"] = "other"  # not connected yet
    assert cli._choose(CATALOG, "images", None, None) == ("other", "ec2")
    assert cli._choose(CATALOG, "images", None, None, picture) == ("other", "ec2")
    assert cli._choose(CATALOG, "images", "usual", None) == ("usual", None)
    assert cli._choose(CATALOG, "images", None, "local") == ("usual", "local")
    running["rented"] = "editor"
    assert cli._choose(CATALOG, "images", None, None) == ("usual", None)  # it only changes pictures
    assert cli._choose(CATALOG, "images", None, None, picture) == ("editor", "ec2")


def test_an_agent_gets_the_text_model_that_runs(running, monkeypatch):
    running["local"] = ["talker:small"]
    ran = []
    monkeypatch.setattr(cli, "load_catalog", lambda *_: CATALOG)
    monkeypatch.setattr(cli, "_run", lambda command, env: ran.append((command, env["OPENAI_MODEL"])))
    monkeypatch.setattr(cli.sys, "argv", ["ai", "env"])
    cli.main()
    assert ran == [(["env"], "talker:small")]


def test_last_is_the_newest_picture(tmp_path):
    with pytest.raises(ValueError, match="no last picture"):
        cli._picture("last", tmp_path)
    for age, name in enumerate(["new", "old"]):
        (tmp_path / name).mkdir()
        (tmp_path / name / "x.png").touch()
        os.utime(tmp_path / name / "x.png", (1000 - age, 1000 - age))
    assert cli._picture("last", tmp_path) == tmp_path / "new/x.png"
