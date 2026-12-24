"""`ai backup` and `ai backups`, with a folder. test_ec2.py has the machine that saves to Amazon, and
test_copies.py how what's saved is used."""

import json
import os
import shutil
import subprocess

import pytest
from folders import write

SOURCE = "maker/model@" + "a" * 40
MODEL = {"run": {"source": SOURCE, "gpu_memory": 1}}


@pytest.fixture
def ai(tmp_path):
    drive = tmp_path / "drive"
    drive.mkdir()
    storage = {"drive": {"at": str(drive)}, "gone": {"at": str(tmp_path / "nowhere")}}
    small = {"run": {"source": SOURCE, "gpu_memory": 0}}
    models = {
        "big": {"run": MODEL["run"] | {"loras": True}},
        "small": small,
        "rented": {"hosted": {"api": {"id": "x"}}},
    }
    write(
        tmp_path,
        {"output": str(tmp_path / "out"), "storage": storage, "archive": {"huge": SOURCE}, "models": models},
    )
    for name, source in {"ink": SOURCE, "own": "~/own.safetensors"}.items():
        (tmp_path / "models/big/loras" / name).mkdir(parents=True)
        (tmp_path / "models/big/loras" / name / "lora.toml").write_text(f'source = "{source}"')
    for name in ("big", "small"):
        (tmp_path / "models" / name / "Dockerfile").write_text("FROM x")
    # An image is its build, and saving one gives that.
    (tmp_path / "docker").write_text("""#!/bin/sh
case "$1" in
  image) cat "$STATE/image" 2>/dev/null ;;
  build) [ ! -e "$STATE/broken" ] || exit 1
    for a; do case "$a" in build=*) echo "${a#build=}" >"$STATE/image" ;; esac; done ;;
  save) cat "$STATE/image"; [ ! -e "$STATE/cut" ] ;;
esac
""")
    (tmp_path / "docker").chmod(0o755)

    def run(*arguments):
        env = os.environ | {
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "AI_CONFIG": str(tmp_path),
            "STATE": str(tmp_path),
        }
        return subprocess.run([shutil.which("ai"), *arguments], env=env, capture_output=True, text=True)

    return run


def keep_model(tmp_path, name="big", source=SOURCE):
    (tmp_path / "drive" / name).mkdir()
    (tmp_path / "drive" / name / "SAVED.json").write_text(json.dumps({"source": source, "bytes": 2e9}))


def test_a_server_is_saved_once_and_again_when_it_changes(ai, tmp_path):
    keep_model(tmp_path)
    done = ai("save", "big", "--to", "drive")
    assert "drive already has big's model" in done.stdout and done.returncode == 0
    listing = json.loads((tmp_path / "drive/servers/big.json").read_text())
    assert listing["build"] == (tmp_path / "image").read_text().strip()
    assert listing["bytes"] == (tmp_path / "drive/servers/big.tar.zst").stat().st_size
    assert "already has big's server" in ai("save", "big", "--to", "drive").stdout

    (tmp_path / "models/big/Dockerfile").write_text("FROM y")
    assert "server  0.0 GB, another version, so it isn't used" in ai("saved").stdout
    assert "saved the server" in ai("save", "big", "--to", "drive", "--only", "server").stdout
    assert json.loads((tmp_path / "drive/servers/big.json").read_text())["build"] != listing["build"]


@pytest.mark.parametrize("problem", ["broken", "cut"])
def test_a_server_that_isnt_whole_isnt_kept(ai, tmp_path, problem):
    (tmp_path / problem).touch()
    assert ai("save", "small", "--to", "drive").returncode == 1
    assert not list((tmp_path / "drive").rglob("*.json"))
    assert not list((tmp_path / "drive").rglob("*.zst"))


def test_another_version_of_a_model_is_never_replaced(ai, tmp_path):
    keep_model(tmp_path, source="maker/model@old")
    done = ai("save", "big", "--to", "drive")
    assert "another version of big" in done.stderr and "first delete" in done.stderr
    assert not (tmp_path / "drive/servers").exists()


def test_what_cant_be_saved_is_refused(ai):
    assert "nothing says where 'rented' comes from" in ai("save", "rented", "--to", "drive").stderr
    assert "small has no model of its own" in ai("save", "small", "--to", "drive", "--only", "model").stderr
    assert "has no server" in ai("save", "huge", "--to", "drive", "--only", "server").stderr
    assert "invalid choice" in ai("save", "big", "--to", "moon").stderr
    assert "only a storage at Amazon can freeze" in ai("save", "big", "--to", "drive", "--frozen").stderr
    assert "nowhere isn't there" not in ai("save", "big", "--to", "drive", "--frozen").stderr


def test_the_list_says_whats_saved_and_what_isnt(ai, tmp_path):
    keep_model(tmp_path)
    keep_model(tmp_path, "stranger")
    ai("save", "small", "--to", "drive")
    listed = ai("saved")
    assert "big                      model   2.0 GB\n" in listed.stdout
    assert "stranger                 model   2.0 GB, no model here uses it" in listed.stdout
    assert "small                    server  0.0 GB\n" in listed.stdout
    assert "Not saved: big (server), big/ink (LoRA), big/own (LoRA)\n" in listed.stdout
    assert "can't look in gone" in listed.stderr and listed.returncode == 1


def test_a_lora_is_saved_beside_the_models(ai, tmp_path):
    (tmp_path / "drive/loras/big").mkdir(parents=True)
    keep_model(tmp_path, "loras/big/ink")
    assert "already has loras/big/ink's model" in ai("save", "big/ink", "--to", "drive").stdout
    assert "loras/big/ink            model   2.0 GB\n" in ai("saved").stdout
    assert "nothing says" not in ai("saved").stderr


def test_a_lora_of_your_own_can_be_saved_and_brought_back(ai, tmp_path):
    assert "but it isn't there" in ai("save", "big/own", "--to", "drive").stderr
    trained = tmp_path / "out/big/loras/fox"
    trained.mkdir(parents=True)
    (trained / "step-00002.safetensors").write_text("new")
    (trained / "step-00001.safetensors").write_text("old")
    (trained / "lora.toml").write_text('source = "step-00002.safetensors"\nbegin = "A föx."')
    assert "Saved loras/big/fox" in ai("save", "big/fox", "--to", "drive").stdout
    assert "already has loras/big/fox" in ai("save", "big/fox", "--to", "drive").stdout
    assert "loras/big/fox            model   0.0 GB\n" in ai("saved").stdout
    assert "is here already" in ai("save", "big/fox", "--from", "drive").stderr

    shutil.rmtree(trained)
    assert "To bring it back: ai backup big/fox --from drive" in ai("saved").stdout
    assert "big/fox is back" in ai("save", "big/fox", "--from", "drive").stdout
    assert {file.name for file in trained.iterdir()} == {"lora.toml", "step-00002.safetensors"}
    assert (trained / "step-00002.safetensors").read_text() == "new"
    assert "fox" in (trained / "lora.toml").read_text() or "föx" in (trained / "lora.toml").read_text()

    shutil.rmtree(trained)
    (tmp_path / "drive/loras/big/fox/step-00002.safetensors").write_text("bad")
    assert "isn't what was saved" in ai("save", "big/fox", "--from", "drive").stderr
    assert not trained.exists()
    for name in ("big/ink", "big/nothing", "big"):
        assert ai("save", name, "--from", "drive").returncode == 1
