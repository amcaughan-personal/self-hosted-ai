"""A model's alias works wherever its name does, and is what's shown."""

import shutil
import subprocess

import pytest
from folders import write

from connect import __main__ as cli
from connect.catalog import full_name, load_catalog, short_name

LONG = {"alias": "short", "hosted": {"api": {"id": "x"}}, "about": "good"}
CATALOG = {
    "backends": {"api": {"base_url": "http://localhost:1"}, "local": {"base_url": "http://localhost:1"}},
    "models": {"long-name-7b": LONG, "plain": {"hosted": {"api": {"id": "y"}}}},
}


def test_one_without_an_alias_keeps_its_name():
    assert [full_name(CATALOG, name) for name in ("short", "long-name-7b", "plain", "other")] == [
        *("long-name-7b", "long-name-7b", "plain", "other")
    ]
    assert short_name(CATALOG, "long-name-7b") == "short"
    assert short_name(CATALOG, "plain") == "plain"
    assert cli._models(CATALOG) == "  short api  good  [long-name-7b]\n  plain api"


def test_commands_take_either(tmp_path, monkeypatch):
    write(tmp_path, CATALOG)
    monkeypatch.setenv("AI_CONFIG", str(tmp_path))
    ai = shutil.which("ai")
    for name in ("short", "long-name-7b"):
        done = subprocess.run(
            [ai, "printenv", "OPENAI_MODEL", "--model", name], capture_output=True, text=True
        )
        assert done.stdout == "x\n"
        for command in (["start", name, "--on", "local"], ["save", name, "--to", "s3"]):
            said = subprocess.run([ai, *command], capture_output=True, text=True).stderr
            assert "long-name-7b" in said or "invalid choice" in said or "always ready" in said


@pytest.mark.parametrize("alias", ["plain", "short"])
def test_two_models_cant_share_a_name(tmp_path, alias):
    write(tmp_path, {"models": CATALOG["models"] | {"third": {"alias": alias}}})
    with pytest.raises(ValueError, match=f"more than one model is called {alias}"):
        load_catalog(tmp_path)
