"""`ai backup` and `ai backups`, with a folder. test_ec2.py has the machine that saves to Amazon, and
test_copies.py how what's saved is used."""

import json
import os
import re
import shutil
import subprocess

import pytest
from folders import write

from connect import storage

SOURCE = "maker/model@" + "a" * 40
BACKUP = {"models": "drive", "servers": ["drive", "gone"], "loras": "drive"}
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
        {
            "output": str(tmp_path / "out"),
            "storage": storage,
            "backup": BACKUP,
            "archive": {"huge": SOURCE},
            "models": models,
        },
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
  save) rm -rf "$STATE/made"; mkdir -p "$STATE/made/blobs/sha256"; cd "$STATE/made"
    head -c 2000000 /dev/zero >layer; mv layer "blobs/sha256/$(sha256sum layer | cut -d' ' -f1)"
    cp "$STATE/image" manifest.json
    if [ -e "$STATE/cut" ]; then tar -c * | head -c 1500000; exit 1; fi
    tar -c * ;;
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
    [layer] = (tmp_path / "drive/servers/layers").iterdir()
    assert listing["parts"] == [f"layers/{layer.name}", "big.tar.zst"]
    assert listing["bytes"] == sum((tmp_path / "drive/servers" / p).stat().st_size for p in listing["parts"])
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


def test_servers_share_their_layers(ai, tmp_path):
    assert "saved a layer" in ai("save", "big", "--to", "drive", "--only", "server").stdout
    assert "a layer is there already" in ai("save", "small", "--to", "drive").stdout
    assert len(list((tmp_path / "drive/servers/layers").iterdir())) == 1
    assert "together they take 0.0 GB" in ai("saved").stdout and "No server uses" not in ai("saved").stdout
    [layer] = (tmp_path / "drive/servers/layers").iterdir()
    layer.unlink()
    assert ai("saved").stdout.count("part of it is missing") == 2
    assert "saved a layer" in ai("save", "small", "--to", "drive").stdout
    assert "part of it is missing" not in ai("saved").stdout
    for name in ("big", "small"):
        (tmp_path / f"drive/servers/{name}.json").unlink()
    assert "No server uses 1 files" in ai("saved").stdout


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
    assert "Not in drive: big (server), big/ink (LoRA), big/own (LoRA)\n" in listed.stdout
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


def set_backup(tmp_path, text):
    config = tmp_path / "config.toml"
    before = re.sub(r'(?m)^"backup" = .*$', "", config.read_text().partition("[backup]")[0])
    config.write_text(f"{before}\n[backup]\n{text}\n")


def test_each_thing_goes_where_backup_says(ai, tmp_path):
    set_backup(tmp_path, 'servers = ["drive", "gone"]')
    assert "gone isn't there" in ai("save", "small").stderr
    (tmp_path / "nowhere").mkdir()
    assert ai("save", "small").returncode == 0
    assert (tmp_path / "drive/servers/small.json").exists() and (
        tmp_path / "nowhere/servers/small.json"
    ).exists()

    set_backup(tmp_path, 'servers = "drive"\nsmall = []')
    assert "nothing under [backup] says where to save small" in ai("save", "small").stderr
    set_backup(tmp_path, 'smal = "drive"')
    assert "[backup] has smal, which isn't a model" in ai("save", "small").stderr
    assert "[backup] has smal" in ai("saved").stderr
    set_backup(tmp_path, 'servers = "moon"')
    assert "[backup] has moon, which isn't a storage" in ai("save", "small").stderr


def test_all_of_it_needs_a_person(ai, tmp_path):
    keep_model(tmp_path)
    set_backup(tmp_path, 'models = "drive"\nservers = "drive"\n"big/ink" = []\nloras = "drive"')
    done = ai("save", "--all")
    assert "only a person can agree" in done.stderr and done.returncode == 1
    assert "Skipped: the LoRA big/own should be at" in done.stderr
    assert re.search(
        r"big +server +about 12.0 GB\n +small +server +about 0.1 GB\nTo drive: 12 GB\n", done.stdout
    )
    assert not (tmp_path / "drive/servers").exists()

    set_backup(tmp_path, 'models = "drive"')
    assert "Everything is saved" in ai("save", "--all").stdout
    assert ai("save").returncode == 2 and ai("save", "big", "--all").returncode == 2


def test_a_lora_thats_kept_in_a_storage_isnt_copied_there_again(ai, tmp_path):
    (tmp_path / "drive/mine.safetensors").write_text("mine")
    (tmp_path / "models/big/loras/own/lora.toml").write_text('source = "drive:mine.safetensors"')
    assert "big/own" not in ai("saved").stdout
    assert "nothing under [backup]" in ai("save", "big/own").stderr


@pytest.mark.parametrize("agrees", [True, False])
def test_a_person_is_asked_before_a_machine_is_rented(tmp_path, monkeypatch, capsys, agrees):
    rented = []
    monkeypatch.setattr(storage.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(storage.sys.stderr, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(storage, "ask", lambda question: agrees)
    monkeypatch.setattr(storage, "aws", lambda *_, **__: "{}")
    monkeypatch.setattr(storage, "_size", lambda *_: 100e9)
    monkeypatch.setattr(storage.saver, "rent", lambda jobs, *_: rented.extend(jobs))
    catalog = {"storage": {"s3": {"at": "s3://bucket"}}, "models": {"big": MODEL | {"folder": tmp_path}}}
    done = storage.save(catalog, ["big", "--to", "s3", "--only", "model"])
    assert "To s3: 100 GB, about $2.30 a month" in capsys.readouterr().out
    assert (done, len(rented)) == ((0, 1) if agrees else (1, 0))


def test_what_would_work_with_only_the_copies(ai, tmp_path):
    assert "With only drive, this computer could run:\n  nothing yet" in ai("backup", "--check").stdout
    keep_model(tmp_path)
    assert "Not complete: big (no server)" in ai("backup", "--check").stdout
    ai("save", "big", "small", "--to", "drive")
    (tmp_path / "drive/loras/big").mkdir(parents=True)
    keep_model(tmp_path, "loras/big/ink")
    done = ai("backup", "--check")
    assert re.search(r"big +text, needs a 1 GB GPU, with ink\n +small +text\n", done.stdout)
    assert "Not complete" not in done.stdout and "can't look in gone" in done.stderr
