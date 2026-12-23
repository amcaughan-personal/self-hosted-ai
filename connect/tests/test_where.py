"""Where models run. Without --model, a command goes to what's running."""

import inspect
import os
from types import SimpleNamespace

import pytest

from connect import __main__ as cli
from connect import actions, where
from connect.place import Place, Up

SERVE = {"source": "a/b@c", "serve": {"gpu_memory": 48}}
CATALOG = {
    "backends": {
        "ec2": {"base_url": "ec2"},
        "local": {"base_url": "local"},
        "hosted": {"base_url": "x"},
    },
    "models": {
        "usual": SERVE | {"makes": "images"},
        "editor": SERVE | {"makes": "images", "does": ["change"]},
        "other": SERVE | {"makes": "images", "does": ["new", "redraw"]},
        "hearer": {"makes": "transcripts", "serve": {"server": "container"}},
        "talker": {"ids": {"local": "talker:small", "hosted": "t"}},
    },
}


@pytest.fixture
def here(monkeypatch):
    """What answers at each address, and what's on the rented machine."""
    here = {"rented": None}
    for module in (cli, actions):
        monkeypatch.setattr(module, "running", where.running)
    for module in (cli, where):
        monkeypatch.setattr(module, "served", lambda address: here.get(address, []))
    monkeypatch.setattr(where.PLACES["ec2"], "now", lambda _: Up(here["rented"], False, ""))
    return here


def chosen(*asked):
    return actions.choose(*asked)[:2]


def test_the_default_is_used_when_nothing_suitable_runs(here, tmp_path):
    picture = tmp_path / "x.png"
    picture.touch()
    assert chosen(CATALOG, "images", None, None) == ("usual", None)
    assert chosen(CATALOG, "images", None, None, picture) == ("editor", None)
    here["local"] = ["talker:small"]
    assert chosen(CATALOG, "images", None, None) == ("usual", None)


def test_what_runs_is_used_if_it_can_do_it(here, tmp_path):
    picture = tmp_path / "x.png"
    picture.touch()
    here["rented"] = "other"  # not connected yet
    assert chosen(CATALOG, "images", None, None) == ("other", "ec2")
    assert chosen(CATALOG, "images", None, None, picture) == ("editor", None)  # `other` would redraw it all
    assert chosen(CATALOG, "images", None, None, picture, "redraw") == ("other", "ec2")
    assert chosen(CATALOG, "images", "usual", None) == ("usual", None)
    assert chosen(CATALOG, "images", None, "local") == ("usual", "local")
    here["rented"] = "editor"
    assert chosen(CATALOG, "images", None, None) == ("usual", None)  # it only changes pictures
    assert chosen(CATALOG, "images", None, None, picture) == ("editor", "ec2")


def test_an_agent_gets_the_text_model_that_runs(here, monkeypatch):
    here["local"] = ["talker:small"]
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


@pytest.mark.parametrize("name", where.PLACES)
def test_a_place_does_all_that_the_others_do(name):
    for function in (name for name in vars(Place) if not name.startswith("_")):
        ours = inspect.signature(getattr(where.PLACES[name], function))
        asked = inspect.signature(getattr(Place, function))
        assert len(ours.parameters) == len(asked.parameters) - 1  # without `self`


def test_a_new_place_needs_only_to_be_listed(here, monkeypatch):
    """Such as a cluster: nothing else has to know about it."""
    cluster = SimpleNamespace(
        fits=lambda needs: needs.get("gpu_memory", 0) > 40,
        price=lambda _: "$3.00 an hour",
        about=lambda: ("the cluster", "2 min"),
        now=lambda _: Up("usual", True, "$3.00 so far"),
        so_far=lambda: "$3.00 so far",
    )
    monkeypatch.setitem(where.PLACES, "cluster", cluster)
    catalog = CATALOG | {"backends": CATALOG["backends"] | {"cluster": {"base_url": "c"}}}
    assert where.places(catalog, "usual") == {"ec2": "usual", "cluster": "usual"}
    assert where.places(catalog, "talker") == {"local": "talker:small", "hosted": "t"}
    assert where.resolve(catalog, "usual", "cluster").base_url == "c"
    assert list(where.running(catalog)) == [("usual", "cluster")]
    assert "usual  ec2 ($1.86 an hour), cluster ($3.00 an hour)" in cli._models(catalog)
    assert where.about("cluster") == ("the cluster", "2 min")


def test_a_model_that_needs_no_gpu_is_never_rented_for(here):
    assert where.places(CATALOG, "hearer") == {"local": "hearer"}
    with pytest.raises(ValueError, match="hearer can't run on ec2"):
        where.resolve(CATALOG, "hearer", "ec2")


def test_a_big_enough_gpu_here_comes_before_a_rented_one(here, monkeypatch):
    monkeypatch.setattr(where.local, "own_gpu", lambda: 48)
    assert where.resolve(CATALOG, "usual").backend == "local"


def test_a_model_too_big_for_a_place_isnt_offered_there(here):
    catalog = CATALOG | {"models": {"huge": {"serve": {"gpu_memory": 999}}}}
    assert where.places(catalog, "huge") == {}
    with pytest.raises(ValueError, match="huge needs a GPU with 999 GB, which ec2 doesn't have"):
        where.resolve(catalog, "huge", "ec2")
    with pytest.raises(ValueError, match="nothing here can run huge"):
        where.resolve(catalog, "huge")
