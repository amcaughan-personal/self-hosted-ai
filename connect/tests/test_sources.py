"""Where servers/vllm.sh gets a model from: the first of `sources` that has this version."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from folders import write

VLLM_SH = Path(__file__).parents[2] / "servers" / "vllm.sh"
BUCKET = "s3://bucket-of-ours"
FAKES = {
    "docker": """#!/bin/sh
[ "$1" != run ] || printf "%s\\n" "$@" >"$STATE/run"
""",
    # Hugging Face has the model, unless it's down. Our own server is always ready.
    "curl": """#!/bin/sh
case "$*" in *huggingface.co*) [ ! -e "$STATE/down" ] ;; esac
""",
    "aws": """#!/bin/sh
case "$2" in
  cp) cat "$STATE$(echo "$3" | sed 's|s3:/||')" ;;
  sync) [ ! -e "$STATE/broken" ] && mkdir -p "$5" ;;
esac
""",
}


@pytest.fixture
def up(tmp_path):
    for name, content in FAKES.items():
        (tmp_path / name).write_text(content)
        (tmp_path / name).chmod(0o755)

    def run(sources, rented=True):
        """What vLLM is told to load, and what was said."""
        model = {"source": "a/b@c1", "serve": {"gpu_memory": 1}}
        write(tmp_path, {"sources": sources, "models": {"m": model}})
        (tmp_path / "models/m/Dockerfile").touch()
        (tmp_path / "run").unlink(missing_ok=True)
        env = os.environ | {
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "AI_CONFIG": str(tmp_path),
            "STATE": str(tmp_path),
            "HOME": str(tmp_path),
        }
        env |= {"COPY_TO": str(tmp_path / "copied"), "SAY": "stage: "} if rented else {}
        done = subprocess.run([VLLM_SH, "up", "m"], env=env, capture_output=True, text=True)
        if not (tmp_path / "run").exists():
            return None, done.stdout + done.stderr
        args = (tmp_path / "run").read_text().splitlines()
        [mounted] = [arg.removesuffix(":/model:ro") for arg in args if arg.endswith(":/model:ro")] or [None]
        assert ("/model" in args) == bool(mounted)
        assert ("a/b" in args) != bool(mounted)
        return mounted or "original", done.stdout

    return run


def saved(folder, version="c1"):
    """A copy whose list of files is too long to pass on in one piece."""
    folder.mkdir(parents=True, exist_ok=True)
    listing = {"source": f"a/b@{version}", "bytes": 1, "files": [{"path": "x" * 80}] * 5000}
    (folder / "SAVED.json").write_text(json.dumps(listing, indent=1))


def test_the_first_place_that_has_it_is_used(up, tmp_path):
    saved(tmp_path / "bucket-of-ours/m")
    assert up([BUCKET, "hugging-face"]) == (
        str(tmp_path / "copied"),
        f"stage: copying the model from {BUCKET}\n"
        f"stage: downloading the server, then loading the model from {tmp_path}/copied\nvLLM is up: m\n",
    )
    assert up(["hugging-face", BUCKET])[0] == "original"


def test_a_place_that_fails_is_passed_over(up, tmp_path):
    found, said = up([BUCKET, "hugging-face"])
    assert found == "original"
    assert f"stage: not in {BUCKET}, so looking further" in said
    saved(tmp_path / "bucket-of-ours/m")
    (tmp_path / "broken").touch()
    assert up([BUCKET, "hugging-face"])[0] == "original"
    (tmp_path / "broken").unlink()
    (tmp_path / "down").touch()
    assert up(["hugging-face", BUCKET])[0] == str(tmp_path / "copied")


def test_another_version_is_never_used(up, tmp_path):
    saved(tmp_path / "bucket-of-ours/m", "c2")
    saved(tmp_path / "drive/m", "c2")
    assert up([BUCKET, str(tmp_path / "drive"), "hugging-face"])[0] == "original"


def test_a_folder_of_our_own_can_come_first(up, tmp_path):
    saved(tmp_path / "drive/m")
    assert up(["~/drive", "hugging-face"], rented=False)[0] == str(tmp_path / "drive/m")


def test_nothing_is_copied_out_of_aws(up, tmp_path):
    saved(tmp_path / "bucket-of-ours/m")
    assert up([BUCKET, "hugging-face"], rented=False)[0] == "original"


def test_if_no_place_answers_an_earlier_download_is_tried_unless_thats_ruled_out(up, tmp_path):
    (tmp_path / "down").touch()
    found, said = up([BUCKET, "hugging-face"])
    assert found == "original"
    assert "trying what was downloaded before" in said
    found, said = up([BUCKET])
    assert found is None
    assert "stage: FAILED: no place in config.toml has a/b@c1" in said
