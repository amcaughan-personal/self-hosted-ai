"""servers/save_model.py: only complete, correct files may be kept."""

import hashlib
import importlib.util
import io
import json
import re
import tomllib
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "save_model", Path(__file__).parents[2] / "servers" / "save_model.py"
)
save_model = importlib.util.module_from_spec(spec)
spec.loader.exec_module(save_model)

SOURCE = "maker/model@" + "a" * 40
WEIGHTS = bytes(range(256)) * 40
SETTINGS = b"{}"


@pytest.fixture
def hub(monkeypatch):
    """A Hugging Face whose downloads break off after `limit` bytes."""
    hub = {"weights": WEIGHTS, "limit": 3000, "downloads": []}
    listing = {
        "siblings": [
            {"rfilename": "config.json", "size": 2, "blobId": hashlib.sha1(b"blob 2\0{}").hexdigest()},
            {
                "rfilename": "weights.bin",
                "size": len(WEIGHTS),
                "blobId": "",
                "lfs": {"sha256": hashlib.sha256(WEIGHTS).hexdigest()},
            },
            {"rfilename": "other/weights.bin", "size": 2 * 10**9, "blobId": ""},
        ]
    }

    def fetch(url, image="", accept="", start=0):
        if "/api/" in url:
            return io.BytesIO(json.dumps(listing).encode())
        hub["downloads"].append((url.rsplit("/", 1)[1], start))
        content = SETTINGS if url.endswith("config.json") else hub["weights"]
        return io.BytesIO(content[start : start + hub["limit"]])

    monkeypatch.setattr(save_model, "fetch", fetch)
    monkeypatch.setattr(save_model, "PART", 1000)
    monkeypatch.setattr(save_model.time, "sleep", lambda seconds: None)
    return hub


def test_downloads_resume_and_add_up(hub, tmp_path):
    save_model.save(SOURCE, str(tmp_path))
    assert (tmp_path / "weights.bin").read_bytes() == WEIGHTS
    assert ("weights.bin", 3000) in hub["downloads"]
    listing = json.loads((tmp_path / "SAVED.json").read_text())
    assert [f["path"] for f in listing["files"]] == ["config.json", "weights.bin"]


def test_a_model_in_parts_keeps_the_folders_its_index_names(monkeypatch):
    names = ["model_index.json", "all-in-one.bin", "transformer/a.bin", "vae/b.bin", "other-app/c.bin"]
    listing = [{"rfilename": name, "size": 2 * 10**9, "blobId": ""} for name in names]
    listing[0]["size"] = 2
    index = {
        "_class_name": "X",
        "transformer": ["lib", "T"],
        "vae": ["lib", "V"],
        "image_encoder": [None, None],
    }

    def fetch(url, *_):
        return io.BytesIO(json.dumps({"siblings": listing} if "/api/" in url else index).encode())

    monkeypatch.setattr(save_model, "fetch", fetch)
    kept = [file.path for file in save_model.model_files(SOURCE)]
    assert kept == ["model_index.json", "transformer/a.bin", "vae/b.bin"]


def test_a_damaged_file_isnt_kept_and_the_copy_isnt_marked_complete(hub, tmp_path):
    hub["weights"] = WEIGHTS[:-1] + b"?"
    with pytest.raises(ValueError, match=r"weights\.bin doesn't match"):
        save_model.save(SOURCE, str(tmp_path))
    assert not (tmp_path / "weights.bin").exists()
    assert not (tmp_path / "SAVED.json").exists()


def test_running_again_downloads_only_whats_missing(hub, tmp_path):
    save_model.save(SOURCE, str(tmp_path))
    (tmp_path / "config.json").unlink()
    hub["downloads"].clear()
    save_model.save(SOURCE, str(tmp_path))
    assert hub["downloads"] == [("config.json", 0)]


def test_another_version_of_the_same_size_is_replaced(hub, tmp_path):
    (tmp_path / "weights.bin").write_bytes(WEIGHTS[::-1])
    save_model.save(SOURCE, str(tmp_path))
    assert (tmp_path / "weights.bin").read_bytes() == WEIGHTS


def test_every_server_for_a_gpu_is_listed_to_be_saved():
    repo = Path(__file__).parents[2]
    archive = tomllib.loads((repo / "config.toml").read_text())["archive"].values()
    for file in repo.glob("models/*/Dockerfile"):
        if "server" in tomllib.loads((file.parent / "model.toml").read_text())["serve"]:
            continue  # it's built from its source
        [image] = re.findall(r"^FROM (\S+)", file.read_text(), re.MULTILINE)
        assert f"docker:{image}" in [entry["source"] for entry in archive], file


def test_the_exact_version_is_required(tmp_path):
    with pytest.raises(SystemExit, match="exact version"):
        save_model.save("maker/model", str(tmp_path))
