import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from botocore.exceptions import EndpointConnectionError
from folders import write

from connect import __main__ as cli
from connect import help
from connect.actions import can
from connect.agents import launch, launch_task
from connect.catalog import load_catalog, makes, served
from connect.drill import check, connections, drill
from connect.where import places, resolve

REPO = Path(__file__).parents[2]

CATALOG = {
    "backends": {
        "hosted": {"base_url": "https://api.example.com/v1", "key": {"env": "EXAMPLE_KEY"}},
        "home": {"base_url": "http://localhost:1/v1", "context": 1000},
        "aws": {"base_url": "https://aws.example.com/v1", "key": {"bedrock": "us-east-2"}},
    },
    "models": {
        "small": {
            "context": 8000,
            "hosted": {"hosted": {"id": "vendor/small-v1"}, "home": {"id": "small:latest"}},
        },
        "big": {"context": 8000, "hosted": {"aws": {"id": "big-v1"}}},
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


def test_without_aws_the_error_says_what_else_there_is(monkeypatch):
    def fail(region):
        raise EndpointConnectionError(endpoint_url="https://aws.example.com")

    monkeypatch.setattr("aws_bedrock_token_generator.provide_token", fail)
    with pytest.raises(
        ValueError, match="aws needs AWS, and signing in to it failed: Could not connect.*\n.*ai models"
    ):
        resolve(CATALOG, "big")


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
    env = os.environ | {"AI_CONFIG": str(write(tmp_path, CATALOG))}
    return subprocess.run([sys.executable, "-m", "connect", *args], env=env, capture_output=True, text=True)


def test_any_command_gets_the_connection_and_its_own_arguments(tmp_path):
    show = "import os,sys; print(os.environ['OPENAI_BASE_URL'], os.environ['OPENAI_MODEL'], sys.argv[1:])"
    run = ai(
        tmp_path, sys.executable, "-c", show, "--model", "small", "--on", "home", "a", "--mode", "x", "-h"
    )
    assert run.stdout.strip() == "http://localhost:1/v1 small:latest ['a', '--mode', 'x', '-h']"


def test_command_line_mistakes_fail_cleanly(tmp_path):
    assert ai(tmp_path, "models").stdout.split() == ["big", "aws", "small", "hosted,", "home"]
    assert "which model? Add --model" in ai(tmp_path, "opencode").stderr
    missing = ai(tmp_path, "no-such-agent", "--model", "small")
    assert (missing.returncode, missing.stderr) == (
        1,
        "ai: no-such-agent isn't installed (`ai help` says how to use ai)\n",
    )


def test_your_own_file_adds_to_the_shared_one(tmp_path):
    shared, own = write(tmp_path, CATALOG), tmp_path / "own.toml"
    assert load_catalog(shared, own)["backends"] == CATALOG["backends"]
    own.write_text('output = "~/pics"\nbackends.mine.base_url = "http://mine"')
    catalog = load_catalog(shared, own)
    assert catalog["output"] == "~/pics"
    assert catalog["backends"] == CATALOG["backends"] | {"mine": {"base_url": "http://mine"}}


def test_each_folder_with_a_model_toml_is_a_model_and_defaults_come_first(tmp_path):
    models = {"a": {"about": "x"}, "b": {}, "z": {"default": True}}
    (write(tmp_path, {"models": models}) / "models/not-one").mkdir()
    found = load_catalog(tmp_path)["models"]
    assert list(found) == ["z", "a", "b"]
    assert found["a"] == {"about": "x", "folder": tmp_path / "models/a"}


def test_the_repo_has_one_default_for_each_thing_that_models_make():
    models = load_catalog(REPO)["models"].values()
    kinds = {model["makes"] for model in models if "makes" in model}
    assert sorted(model["makes"] for model in models if model.get("default")) == sorted(kinds)


def test_your_settings_say_where_pictures_go(tmp_path):
    def saves_in():
        command = [sys.executable, "-m", "connect", "help", "settings"]
        env = {k: v for k, v in os.environ.items() if k != "AI_CONFIG"} | {"HOME": str(tmp_path)}
        text = subprocess.run(command, env=env, capture_output=True, text=True).stdout
        return re.search(r"are saved \(now (.*)\)", text)[1]

    assert saves_in() == f"{tmp_path}/ai-output"
    config = tmp_path / ".config/ai/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('output = "~/pics"')
    assert saves_in() == f"{tmp_path}/pics"


def test_help_lists_what_there_is_and_agents_keep_their_own(tmp_path):
    for args in (["help"], ["--help"]):
        run = ai(tmp_path, *args)
        assert run.returncode == 0
        assert "ai help <model>" in run.stdout
    assert "small hosted, home" in ai(tmp_path, "models").stdout == ai(tmp_path, "help", "models").stdout
    assert "https://api.example.com/v1" in ai(tmp_path, "help", "settings").stdout
    assert "no command or model called nothing" in ai(tmp_path, "help", "nothing").stderr
    assert "ai help image" in ai(tmp_path, "image").stderr
    for topic in ("train", "backup", "ec2", "exec", "agents", "drill"):
        assert f"ai {topic if topic != 'agents' else '<agent>'}" in ai(tmp_path, "help", topic).stdout
    assert "usage: " in ai(tmp_path, sys.executable, "--help").stdout


def test_help_says_what_each_model_in_the_repo_can_be_told():
    catalog = load_catalog(REPO)
    for name, entry in catalog["models"].items():
        shown = help.about(catalog, name, REPO, REPO)
        for option, details in entry.get("options", {}).items():
            assert details["about"] in shown and f"--{option}" in shown
            assert details.get("for") in (None, *can(catalog, name))
        assert all(tip in shown for tip in entry.get("prompt", {}).get("tips", []))
        if makes(catalog, name) != "text":
            assert "options" in entry
    assert "z-image:" in help.about(catalog, "image", REPO, REPO)
    assert "wan-big:" not in help.about(catalog, "image", REPO, REPO)


@pytest.mark.parametrize(("option", "why"), [({"count": {}}, "called count"), ({"size": {"x": 1}}, "has x")])
def test_an_option_that_cannot_work_is_an_error(tmp_path, option, why):
    write(tmp_path, {"models": {"a": {"options": option}}})
    with pytest.raises(ValueError, match=rf"models/a/model.toml: .*{why}"):
        load_catalog(tmp_path)


def test_every_model_in_the_repo_resolves_on_every_backend(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAEXAMPLE")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "example")
    catalog = load_catalog(REPO)
    for backend in catalog["backends"].values():
        if variable := backend.get("key", {}).get("env"):
            monkeypatch.setenv(variable, "example")
    for name in catalog["models"]:
        for backend in places(catalog, name):
            assert resolve(catalog, name, backend).model_id


FAKE_AGENT = """#!/bin/sh
[ -f in.txt ] && cat in.txt > out.txt
"""


@pytest.fixture
def task(tmp_path):
    folder = tmp_path / "tasks" / "copy"
    (folder / "files").mkdir(parents=True)
    (folder / "files" / "in.txt").write_text("hi\n")
    (folder / "task.toml").write_text('prompt = "copy it"\nexpect."out.txt" = "hi"')
    return folder


def test_a_drill_runs_each_task_in_its_own_folder_and_checks_it(tmp_path, monkeypatch, task):
    agent = tmp_path / "bin" / "run-task"
    agent.parent.mkdir()
    agent.write_text(FAKE_AGENT)
    agent.chmod(0o755)
    monkeypatch.setenv("PATH", f"{agent.parent}:{os.environ['PATH']}")
    home = resolve(CATALOG, "small", "home")
    [[passed]] = drill("run-task", [task], [home], timeout=10)
    assert (passed.model, passed.backend, passed.task, passed.problem) == ("small", "home", "copy", "")
    assert not (task / "files" / "out.txt").exists()
    (task / "files" / "in.txt").write_text("bye")
    [[failed]] = drill("run-task", [task], [home], timeout=10)
    assert failed.problem == "out.txt line 1 is 'bye', not 'hi'"
    agent.write_text("#!/bin/sh\necho no such model >&2; exit 1")
    [[broken]] = drill("run-task", [task], [home], timeout=10)
    assert broken.problem == "run-task failed: no such model"
    agent.write_text("#!/bin/sh\nexec sleep 5")
    [[slow]] = drill("run-task", [task], [home], timeout=1)
    assert slow.problem == "stopped after 1s"


PRICED = {
    "backends": {"api": {"base_url": "http://localhost:1"}},
    "models": {
        "paid": {"hosted": {"api": {"id": "x", "price": {"input": 2.0, "output": 10.0}}}, "context": 9000},
        "other": {"hosted": {"api": {"id": "y"}}, "context": 9000},
    },
}


def test_agents_are_told_the_price():
    _, env = launch(["opencode"], resolve(PRICED, "paid", "api"))
    told = json.loads(env["OPENCODE_CONFIG_CONTENT"])["providers"]["api"]["models"]["paid"]["cost"]
    assert told == {"input": 2.0, "output": 10.0, "cache": {"read": 2.0, "write": 2.0}}
    _, env = launch(["opencode"], resolve(PRICED, "other", "api"))
    assert '"cost"' not in env["OPENCODE_CONFIG_CONTENT"]


def test_a_drill_of_everything_asks_before_it_costs_money(tmp_path, monkeypatch):
    monkeypatch.setattr(cli.shutil, "which", lambda _: "/bin/run-task")
    monkeypatch.setattr(cli, "connections", lambda *_: ([resolve(PRICED, "paid", "api")], []))
    monkeypatch.setattr(cli, "drill", lambda *_: pytest.fail("it ran"))
    with pytest.raises(SystemExit, match="paid on api, which cost money"):
        cli._drill(PRICED, None, None, ["hello"])
    for stream in (cli.sys.stdin, cli.sys.stderr):
        monkeypatch.setattr(stream, "isatty", lambda: True)
    monkeypatch.setattr(cli, "ask", lambda _: False)
    assert cli._drill(PRICED, None, None, ["hello"]) == 1


def test_every_model_on_bedrock_has_its_price():
    for name, model in load_catalog(cli.REPO)["models"].items():
        if bedrock := model.get("hosted", {}).get("bedrock"):
            assert bedrock["price"].keys() >= {"input", "output"}, name


def test_json_is_compared_as_data(tmp_path):
    expect = {"a.json": {"x": 1, "y": 2}}
    assert check(tmp_path, expect) == "no a.json"
    (tmp_path / "a.json").write_text('{"y": 2,\n "x": 1}')
    assert check(tmp_path, expect) == ""
    (tmp_path / "a.json").write_text("```json")
    assert check(tmp_path, expect) == "a.json isn't valid JSON"


def test_backends_that_do_not_answer_are_skipped_and_said_so():
    ready, skipped = connections(CATALOG, "small", "home")
    assert ready == []
    assert skipped[0].startswith("small on home: nothing answers at http://localhost:1/v1")


def test_an_unwatched_opencode_may_only_touch_files(tmp_path):
    _, env = launch_task(
        "opencode", tmp_path, "hi", tmp_path, tmp_path / "own", resolve(CATALOG, "small", "home")
    )
    rules = json.loads(env["OPENCODE_CONFIG_CONTENT"])["permissions"]
    assert env["XDG_DATA_HOME"].startswith(str(tmp_path / "own"))
    assert not env["MISE_DATA_DIR"].startswith(str(tmp_path / "own"))  # or it wouldn't find opencode
    assert rules[0] == {"action": "*", "resource": "*", "effect": "deny"}
    assert {rule["action"] for rule in rules[1:]} == {"read", "edit", "glob", "grep", "list"}


def test_ollamas_models_go_by_their_own_names(monkeypatch):
    listed = io.BytesIO(b'{"data": [{"id": "tune:latest"}, {"id": "tune:20b"}]}')
    monkeypatch.setattr("urllib.request.urlopen", lambda *_, **__: listed)
    assert served("http://here/v1") == ["tune", "tune:20b"]


def test_without_opencode_there_is_a_small_agent(tmp_path, monkeypatch, capfd):
    monkeypatch.setattr(cli.shutil, "which", lambda *_: None)
    monkeypatch.setattr(sys, "argv", ["ai", "opencode", "run", "hi", "--model", "small"])
    with pytest.raises(SystemExit, match="`ai agent` needs nothing"):
        cli.main()
    monkeypatch.setattr(sys, "argv", ["ai", "agent", "--help"])
    monkeypatch.setattr(cli, "_run", lambda command, env: sys.exit(" ".join(command[1:])))
    with pytest.raises(SystemExit, match="small_agent.py --help"):
        cli.main()
