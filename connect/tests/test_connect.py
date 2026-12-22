import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from connect.agents import launch
from connect.catalog import load_catalog, resolve

REPO = Path(__file__).parents[2]

CATALOG = {
    "backends": {
        "hosted": {"base_url": "https://api.example.com/v1", "key": {"env": "EXAMPLE_KEY"}},
        "home": {"base_url": "http://localhost:1/v1", "context": 1000},
        "aws": {"base_url": "https://aws.example.com/v1", "key": {"bedrock": "us-east-2"}},
    },
    "models": {
        "small": {"context": 8000, "ids": {"hosted": "vendor/small-v1", "home": "small:latest"}},
        "big": {"context": 8000, "ids": {"aws": "big-v1"}},
    },
}


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setenv("EXAMPLE_KEY", "secret")


def test_the_same_model_resolves_on_each_backend():
    hosted, home = resolve(CATALOG, "small"), resolve(CATALOG, "small", "home")
    assert (hosted.backend, hosted.model_id, hosted.api_key) == ("hosted", "vendor/small-v1", "secret")
    assert (home.base_url, home.model_id, home.api_key) == ("http://localhost:1/v1", "small:latest", "none")
    assert (hosted.context, home.context) == (8000, 1000)


def test_bedrock_keys_are_made_from_the_aws_session(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "example")
    assert resolve(CATALOG, "big").api_key.startswith("bedrock-api-key-")


def test_mistakes_say_what_to_do(monkeypatch):
    with pytest.raises(ValueError, match="have: small, big"):
        resolve(CATALOG, "huge")
    with pytest.raises(ValueError, match="it's on: aws"):
        resolve(CATALOG, "big", "home")
    monkeypatch.delenv("EXAMPLE_KEY")
    with pytest.raises(ValueError, match=r"needs its API key in \$EXAMPLE_KEY"):
        resolve(CATALOG, "small")


def test_keys_stay_out_of_logs_and_config():
    connection = resolve(CATALOG, "small")
    assert "secret" not in repr(connection)
    _, env = launch(["opencode"], connection)
    assert "secret" not in env["OPENCODE_CONFIG_CONTENT"]


def test_opencode_may_use_only_the_chosen_backend():
    command, env = launch(["opencode", "run", "hi"], resolve(CATALOG, "small", "home"))
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert command == ["opencode", "--standalone", "run", "hi"]
    assert config["model"] == "home/small"
    assert config["providers"]["home"]["models"]["small"]["modelID"] == "small:latest"
    assert [(p["resource"], p["effect"]) for p in config["policies"]] == [("*", "deny"), ("home", "allow")]


def ai(tmp_path, *args):
    catalog = tmp_path / "models.yaml"
    catalog.write_text(json.dumps(CATALOG))
    env = os.environ | {"MODELS_FILE": str(catalog)}
    return subprocess.run([sys.executable, "-m", "connect", *args], env=env, capture_output=True, text=True)


def test_any_command_gets_the_connection_and_its_own_arguments(tmp_path):
    show = "import os,sys; print(os.environ['OPENAI_BASE_URL'], os.environ['OPENAI_MODEL'], sys.argv[1:])"
    run = ai(
        tmp_path, sys.executable, "-c", show, "--model", "small", "--on", "home", "a", "--mode", "x", "-h"
    )
    assert run.stdout.strip() == "http://localhost:1/v1 small:latest ['a', '--mode', 'x', '-h']"


def test_command_line_mistakes_fail_cleanly(tmp_path):
    assert ai(tmp_path, "models").stdout.split()[:3] == ["small", "hosted,", "home"]
    assert "which model? Add --model" in ai(tmp_path, "opencode").stderr
    missing = ai(tmp_path, "no-such-agent", "--model", "small")
    assert (missing.returncode, missing.stderr) == (
        1,
        "ai: no-such-agent isn't installed (`ai help` says how to use ai)\n",
    )


def test_help_lists_what_there_is_and_agents_keep_their_own(tmp_path):
    for args in ([], ["help"], ["--help"]):
        run = ai(tmp_path, *args)
        assert run.returncode == 0
        assert "small              hosted, home" in run.stdout
        assert "https://api.example.com/v1" in run.stdout
    assert "usage: " in ai(tmp_path, sys.executable, "--help").stdout


def test_every_model_in_the_repo_resolves_on_every_backend(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "example")
    catalog = load_catalog(REPO / "models.yaml")
    for backend in catalog["backends"].values():
        if variable := backend.get("key", {}).get("env"):
            monkeypatch.setenv(variable, "example")
    for name, model in catalog["models"].items():
        for backend in model["ids"]:
            assert resolve(catalog, name, backend).model_id
