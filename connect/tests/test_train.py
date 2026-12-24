"""`ai train`, with the real servers/custom.py and a pretend model's half."""

import json
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest
from aws import environment, install
from folders import write
from PIL import Image

from connect import lora, training
from connect.catalog import Connection, load_catalog
from connect.files import ask
from connect.serving import CUSTOM, serving

SERVER = """
import io, json, time
from pathlib import Path
files = {}
def load(model, revision):
    pass
def make(loaded, request):
    Path("asked.json").write_text(json.dumps(request))
    files.clear()
    for step in range(0, request["steps"] + 1, request["save_every"]):
        for number, _ in enumerate(request["try"], 1):
            files[f"step-{step:05}-{number}.jpg"] = Path("test.jpg").read_bytes()
        if step:
            time.sleep(0.05)
            files[f"step-{step:05}.safetensors"] = b"%d" % step
        if request["begin"] == "break":
            raise ValueError("out of memory")
    return b""
def look(name):
    if name:
        return files.get(name)
    return {"step": 1, "files": {name: len(content) for name, content in dict(files).items()}}
"""
TRAIN = {
    "examples": ["pictures", "videos"],
    "toolkit": {"model": {"arch": "paint"}},
    "gpu_memory": 48,
    "steps": 4,
    "save_every": 2,
    "seconds": 60,
    "try": ["a cat"],
}


@pytest.fixture
def server(tmp_path):
    folder = tmp_path / "server"
    folder.mkdir()
    shutil.copy(CUSTOM, folder)
    (folder / "server.py").write_text(SERVER)
    Image.new("RGB", (8, 8), "red").save(folder / "test.jpg")
    with socket.socket() as free:
        free.bind(("localhost", 0))
        port = free.getsockname()[1]
    command = [
        sys.executable,
        "custom.py",
        "a/b",
        "--served-model-name",
        "painter-train",
        "--port",
        str(port),
    ]
    process = subprocess.Popen(command, stderr=subprocess.DEVNULL, cwd=folder)
    for _ in range(100):
        with socket.socket() as look:
            if look.connect_ex(("localhost", port)) == 0:
                break
        time.sleep(0.05)
    yield f"http://localhost:{port}/v1"
    process.kill()
    process.wait()


@pytest.fixture
def catalog(tmp_path, server):
    run = {"source": "a/b@c", "gpu_memory": 24, "loras": True}
    models = {
        "painter": {"alias": "paint", "makes": "images", "run": run, "train": TRAIN},
        "writer": {"run": {"source": "a/b@c", "gpu_memory": 24}},
    }
    backends = {"ec2": {"base_url": server}}
    write(tmp_path, {"output": str(tmp_path / "out"), "backends": backends, "models": models})
    return load_catalog(tmp_path)


@pytest.fixture
def control(monkeypatch):
    """What was started and stopped."""
    did = []
    monkeypatch.setattr(training, "LOOK", 0.02)
    monkeypatch.setattr(training, "bring_up", lambda _, *what: did.append(what) or True)
    monkeypatch.setattr(training, "stop", lambda _, place: did.append(place) or 0)
    return did


@pytest.fixture
def pictures(tmp_path):
    folder = tmp_path / "pictures"
    folder.mkdir()
    Image.new("RGBA", (3000, 1000)).save(folder / "1.png")
    (folder / "1.txt").write_text("a boat\n")
    Image.new("RGB", (8, 8)).save(folder / "2.JPG")
    return str(folder)


def test_a_folder_of_pictures_becomes_a_lora(catalog, control, pictures, tmp_path, capsys):
    folder = training.train(catalog, ["paint", "ink", pictures, "--begin", "Ink.", "--rent", "3"])
    assert folder == tmp_path / "out/painter/loras/ink"
    assert control == [("painter-train", "ec2", 1, 3.0), "ec2"]  # started, then stopped
    assert "1 of the 2 pictures or videos have no description" in capsys.readouterr().err
    asked = json.loads((tmp_path / "server/asked.json").read_text())
    assert [example["says"] for example in asked["examples"]] == ["a boat", ""]
    assert (asked["begin"], asked["steps"], asked["try"]) == ("Ink.", 4, ["a cat"])
    assert {file.name for file in folder.iterdir()} == {
        *("step-00000-1.jpg", "step-00002-1.jpg", "step-00004-1.jpg", "compare.jpg"),
        *("step-00002.safetensors", "step-00004.safetensors", "lora.toml"),
    }
    with Image.open(folder / "compare.jpg") as sheet:
        assert sheet.size == (384, 3 * 384)
    entry = load_catalog(tmp_path)["models"]["painter"]["loras"]["ink"]  # so --lora finds it
    assert (entry["source"], entry["begin"]) == ("step-00004.safetensors", "Ink.")
    file, published = lora._file(catalog, "painter/ink", entry)
    assert (file.read_text(), published) == ("4", "")
    with pytest.raises(ValueError, match="already has a LoRA called ink"):
        training.train(load_catalog(tmp_path), ["paint", "ink", pictures])


def test_it_comes_back_to_one_that_went_on_without_it(catalog, control, pictures, tmp_path, monkeypatch):
    finish = training._finish
    monkeypatch.setattr(training, "_finish", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        training.train(catalog, ["paint", "ink", pictures])
    monkeypatch.setattr(training, "_finish", finish)
    assert lora.training(catalog, "painter") is None
    name, [command, *again] = lora.training(catalog, "painter-train")
    assert (name, command) == ("ink", "train")
    (tmp_path / "server/asked.json").unlink()
    shutil.rmtree(tmp_path / "out")
    with pytest.raises(training.LostTouch, match="it's training ink"):
        training.train(catalog, ["paint", "other", pictures])
    assert "ec2" not in control  # it has something that isn't here yet
    training.train(catalog, again)  # as the menu does
    assert not (tmp_path / "server/asked.json").exists()  # it wasn't asked again
    assert control[-1] == "ec2"


def test_it_stops_the_machine_if_training_fails(catalog, control, pictures, tmp_path):
    with pytest.raises(RuntimeError, match="out of memory"):
        training.train(catalog, ["paint", "ink", pictures, "--begin", "break"])
    assert control[-1] == "ec2"
    assert "ink" not in load_catalog(tmp_path)["models"]["painter"]["loras"]


def test_files_from_an_earlier_try_are_not_mistaken_for_new_ones(catalog, control, pictures, tmp_path):
    folder = tmp_path / "out/painter/loras/ink"
    folder.mkdir(parents=True)
    (folder / "step-00004.safetensors").write_text("9")  # they're always the same size
    (folder / "step-00008.safetensors").write_text("8")
    training.train(catalog, ["paint", "ink", pictures])
    assert (folder / "step-00004.safetensors").read_text() == "4"
    assert not (folder / "step-00008.safetensors").exists()


def test_it_keeps_the_machine_if_the_connection_breaks(catalog, control, pictures, monkeypatch, capsys):
    monkeypatch.setattr(training, "LOST", 0)
    catalog["backends"]["ec2"]["base_url"] = "http://localhost:1/v1"
    with pytest.raises(training.LostTouch):
        training.train(catalog, ["paint", "ink", pictures])
    assert "ec2" not in control
    assert "run the same command again" in capsys.readouterr().err


def test_it_gives_up_when_nothing_happens(catalog, control, pictures, monkeypatch):
    monkeypatch.setattr(training, "STUCK", 0)
    with pytest.raises(RuntimeError, match="stuck"):
        training.train(catalog, ["paint", "ink", pictures])
    assert control[-1] == "ec2"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (["writer", "ink", "."], r"writer can't be trained \(these can: paint\)"),
        (["paint", "a/b", "."], "can't be a name"),
        (["paint", "ink", "nowhere"], "no folder"),
        (["paint", "ink", "empty"], "has no pictures or videos"),
        (["paint", "ink", ".", "--set", "rank=8"], "for one of: steps, save_every"),
        (["paint", "ink", ".", "--set", "steps=1"], "from 1 to 1"),
        (["paint", "ink", "pictures", "--set", "steps=9999"], "too long"),
    ],
)
def test_it_complains_before_anything_is_rented(
    catalog, control, pictures, tmp_path, monkeypatch, change, why
):
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match=why):
        training.train(catalog, change)
    assert not control


def test_saying_no_trains_nothing(catalog, control, pictures, monkeypatch, tmp_path):
    monkeypatch.setattr(training, "bring_up", lambda *_: False)
    assert training.train(catalog, ["paint", "ink", pictures]) is None
    assert not (tmp_path / "out").exists()


def test_every_model_that_can_be_trained_has_a_server_for_it(repo):
    everything = training.with_trainers(repo)
    trainers = everything["models"].keys() - repo["models"].keys()
    assert "z-image-turbo-train" in trainers
    for name in trainers:
        assert len(serving(everything, name)) < 6000  # AWS takes 16 KB for everything a machine starts with
        how = repo["models"][name.removesuffix("-train")]["train"]
        assert set(how["examples"]) <= training.ENDINGS.keys()
        assert how["toolkit"]["model"]["arch"]
        assert repo["models"][name.removesuffix("-train")]["run"]["loras"]


@pytest.fixture
def repo():
    return load_catalog(CUSTOM.parents[1])


@pytest.fixture
def trainer():
    code = (CUSTOM.parent / "train/server.py").read_text()
    code = re.sub(r"^from huggingface_hub.*$", "", code, flags=re.MULTILINE)
    trainer = {"hf_hub_download": lambda *file, revision: f"{file} at {revision}"}
    exec(code, trainer)
    return trainer


def test_a_models_own_settings_come_before_the_usual_ones(trainer, repo):
    how = repo["models"]["z-image-turbo"]["train"]
    request = how | {"begin": "Ink."}
    [process] = trainer["settings"]("/model", request)["config"]["process"]
    assert process["model"]["arch"] == "zimage:turbo" and process["model"]["name_or_path"] == "/model"
    assert process["model"]["assistant_lora_path"].endswith("at 654cd1bf8b3589d9442cb1c5e35221879e1af4f3")
    assert (process["sample"]["sample_steps"], process["sample"]["width"]) == (9, 1024)
    assert process["sample"]["prompts"][0] == "Ink. a cat asleep on a red roof"
    assert process["datasets"][0]["resolution"] == [512, 768, 1024]
    request = repo["models"]["wan2.2-5b"]["train"] | {"begin": "Ink."}
    [process] = trainer["settings"]("/model", request)["config"]["process"]
    assert process["datasets"][0]["num_frames"] == 49 and process["datasets"][0]["caption_ext"] == "txt"
    assert process["sample"]["neg"] == ""  # AI Toolkit's own is False, which stopped Wan


def test_videos_are_examples_too(tmp_path, monkeypatch):
    (tmp_path / "1.MP4").write_bytes(b"film")
    Image.new("RGB", (8, 8)).save(tmp_path / "2.png")
    found = training._examples(tmp_path, ["pictures", "videos"])
    assert [example["kind"] for example in found] == [".mp4", ".jpg"]
    with pytest.raises(ValueError, match="has no pictures \\("):
        (tmp_path / "2.png").unlink()
        training._examples(tmp_path, ["pictures"])
    monkeypatch.setattr(training, "BIGGEST", 3)
    with pytest.raises(ValueError, match="too big"):
        training._examples(tmp_path, ["videos"])


def test_tests_that_are_videos_are_compared_by_their_middle(tmp_path):
    frames = [Image.new("RGB", (64, 64), colour) for colour in ("red", "blue", "green")]
    frames[0].save(tmp_path / "step-00500-1.webp", save_all=True, append_images=frames[1:], lossless=True)
    with Image.open(training._compare(tmp_path)) as sheet:
        red, _, blue = sheet.getpixel((200, 200))
    assert blue > 200 > 50 > red


def test_the_trainer_says_what_it_has_made(trainer, tmp_path):
    """AI Toolkit's own names for files, and its progress, as they are in a real run."""
    trainer["MADE"], trainer["LOG"] = tmp_path / "made", tmp_path / "log"
    samples = tmp_path / "made/lora/samples"
    (samples / ".thumbs").mkdir(parents=True)
    (samples / "1798068023846__000000500_0.jpg").write_bytes(b"new")
    (samples / ".thumbs/1798068023846__000000500_0.jpg.jpg").touch()
    for name in ("lora_000000500.safetensors", "lora.safetensors", "optimizer.pt"):
        (tmp_path / "made/lora" / name).touch()
    trainer["LOG"].write_text(
        "Caching: 3/20 [\rlora:  24%|##  | 477/2000 [08:48<18:17]\rlora:  24%|##  | 478/2000 [08:49"
    )
    trainer["now"].update(steps=2000)
    found = trainer["look"]("")
    assert found["step"] == 478
    assert set(found["files"]) == {"step-00500-1.jpg", "step-00500.safetensors", "step-02000.safetensors"}
    assert trainer["look"]("step-00500-1.jpg") == b"new"
    assert trainer["look"]("../log") is None
    trainer["now"]["running"] = True  # so the newest may be half written
    assert not trainer["look"]("")["files"]


def test_a_file_that_was_cut_off_is_asked_for_again():
    """The connection can break in the middle of one."""
    with socket.create_server(("localhost", 0)) as cut:

        def answer():
            with cut.accept()[0] as caller:
                caller.recv(9999)
                caller.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 9\r\n\r\nhal")

        threading.Thread(target=answer).start()
        address = f"http://localhost:{cut.getsockname()[1]}/v1"
        with pytest.raises(RuntimeError, match="nothing answers"):  # which _follow tries again after
            ask(Connection("ink", "ec2", address, "ink", 0, "none"), "/made/step-1.safetensors")


def test_a_machine_is_not_rented_for_too_short_to_finish(catalog, pictures, tmp_path):
    """The whole command, with a pretend AWS."""
    install(tmp_path)

    def ai(*arguments):
        return subprocess.run(
            [shutil.which("ai"), *arguments],
            env=environment(tmp_path),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
        )

    asked = ("train", "paint", "ink", pictures, "--set", "steps=100")
    done = ai(*asked, "--rent", "2")  # 12 minutes to start, and 100 of a minute each: 1.9 hours, at $1.86
    assert (done.returncode, "is too little" in done.stderr, "$3.47" in done.stderr) == (1, True, True)
    assert "to agree to that beforehand" in ai(*asked).stderr
    assert not (tmp_path / "machine").exists()
