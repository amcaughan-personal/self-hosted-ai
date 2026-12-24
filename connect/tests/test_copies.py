"""Where a model and its server come from when it starts: the first storage that has this version."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from folders import write

from connect.catalog import load_catalog
from connect.serving import serving

GPU_SH = Path(__file__).parents[2] / "servers" / "gpu.sh"
PARTS = ["layers/abc.tar.zst", "m.tar.zst"]
AMAZON = {"at": "s3://ours"}
ELSEWHERE = {"at": "https://s3.example.com/theirs", "profile": "me"}
FAKES = {
    # `image` is the build of the server that's on this machine.
    "docker": """#!/bin/sh
case "$1" in
  image) case "$*" in *Labels*) cat "$STATE/image" 2>/dev/null ;; esac ;;
  load) cat >"$STATE/image" ;;
  build) echo built >>"$STATE/log"
    for a; do case "$a" in build=*) echo "${a#build=}" >"$STATE/image" ;; esac; done ;;
  run) printf "%s\\n" "$@" >"$STATE/run" ;;
esac
""",
    "curl": "#!/bin/sh\n",  # our own server is always ready
    # Buckets are folders in STATE.
    "aws": """#!/bin/sh
echo "$*" >>"$STATE/log"
while [ "$1" != s3 ]; do shift; done
case "$2" in
  cp) cat "$STATE/$(echo "$3" | sed 's|s3://||')" ;;
  sync) [ ! -e "$STATE/broken" ] && mkdir -p "$5" ;;
esac
""",
}


@pytest.fixture
def up(tmp_path):
    for name, content in FAKES.items():
        (tmp_path / name).write_text(content)
        (tmp_path / name).chmod(0o755)

    def run(storage, rented=False):
        """The model that vLLM is told to load, and what was said."""
        model = {"run": {"source": "a/b@c1", "gpu_memory": 1}}
        write(tmp_path, {"storage": storage, "models": {"m": model}})
        (tmp_path / "models/m/Dockerfile").write_text("FROM x")
        for left in ("run", "log", "image"):
            (tmp_path / left).unlink(missing_ok=True)
        env = os.environ | {
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "AI_CONFIG": str(tmp_path),
            "STATE": str(tmp_path),
            "HOME": str(tmp_path),
        }
        env |= {"COPY_TO": str(tmp_path / "copied"), "SAY": "stage: "} if rented else {}
        done = subprocess.run([GPU_SH, "up", "m"], env=env, capture_output=True, text=True, check=True)
        args = (tmp_path / "run").read_text().splitlines()
        [mounted] = [arg.removesuffix(":/model:ro") for arg in args if arg.endswith(":/model:ro")] or [None]
        assert ("/model" in args) == bool(mounted)
        assert ("a/b" in args) != bool(mounted)
        return mounted or "original", done.stdout

    return run


def save_model(folder, version="c1"):
    """A copy whose list of files is too long to pass on in one piece."""
    (folder / "m").mkdir(parents=True, exist_ok=True)
    listing = {"source": f"a/b@{version}", "bytes": 1, "files": [{"path": "x" * 80}] * 5000}
    (folder / "m/SAVED.json").write_text(json.dumps(listing, indent=1))


def save_server(tmp_path, folder, build=None):
    """The build that this model's folder makes, unless it's another."""
    model = {"run": {"source": "a/b@c1", "gpu_memory": 1}}
    write(tmp_path, {"models": {"m": model}})
    (tmp_path / "models/m/Dockerfile").write_text("FROM x")
    [now] = [li[6:] for li in serving(load_catalog(tmp_path), "m").splitlines() if li.startswith("build=")]
    (folder / "servers").mkdir(parents=True, exist_ok=True)
    (folder / "servers/m.json").write_text(json.dumps({"build": build or now, "parts": PARTS}))
    (folder / "servers/layers").mkdir(exist_ok=True)
    for part, content in zip(PARTS, ((build or now)[:5], (build or now)[5:]), strict=True):
        (folder / "servers" / part).write_text(content)


def test_a_rented_machine_uses_both_copies(up, tmp_path):
    save_model(tmp_path / "ours")
    save_server(tmp_path, tmp_path / "ours")
    assert up({"s3": AMAZON}, rented=True) == (
        str(tmp_path / "copied"),
        "stage: copying the model from s3\nstage: loading the server from s3\nstage: loading the model\n"
        "It's up: m\n",
    )
    assert "built" not in (tmp_path / "log").read_text()


def test_each_is_looked_for_on_its_own(up, tmp_path):
    save_server(tmp_path, tmp_path / "ours")
    model, said = up({"s3": AMAZON}, rented=True)
    assert model == "original"
    assert "the model isn't in s3, so looking further" in said and "loading the server from s3" in said

    (tmp_path / "ours/servers/m.json").unlink()
    save_model(tmp_path / "ours")
    model, said = up({"s3": AMAZON}, rented=True)
    assert model == str(tmp_path / "copied")
    assert "the server isn't in s3" in said and "building the server" in said


def test_storages_are_used_in_order(up, tmp_path):
    save_model(tmp_path / "drive")
    save_model(tmp_path / "older drive")
    first, second = {"at": "~/drive"}, {"at": str(tmp_path / "older drive")}
    assert up({"a": first, "b": second})[0] == str(tmp_path / "drive/m")
    assert up({"b": second, "a": first})[0] == str(tmp_path / "older drive/m")
    assert up({"gone": {"at": "/nowhere"}, "a": first})[0] == str(tmp_path / "drive/m")


def test_another_version_is_never_used(up, tmp_path):
    save_model(tmp_path / "drive", "c2")
    save_server(tmp_path, tmp_path / "drive", "another")
    model, said = up({"drive": {"at": "~/drive"}})
    assert model == "original" and "building the server" in said
    # Not even if its list is wrong.
    save_server(tmp_path, tmp_path / "drive")
    (tmp_path / "drive/servers/m.tar.zst").write_text("another")
    assert "building the server" in up({"drive": {"at": "~/drive"}})[1]


def test_a_server_with_a_missing_layer_isnt_used(up, tmp_path):
    save_server(tmp_path, tmp_path / "drive")
    assert "building" not in up({"drive": {"at": "~/drive"}})[1]
    (tmp_path / "drive/servers" / PARTS[0]).unlink()
    assert "building the server" in up({"drive": {"at": "~/drive"}})[1]


def test_a_copy_that_fails_is_passed_over(up, tmp_path):
    save_model(tmp_path / "ours")
    (tmp_path / "broken").touch()
    model, said = up({"s3": AMAZON}, rented=True)
    assert model == "original" and "downloading the model" in said


def test_a_bucket_of_another_company_is_asked_at_its_own_address(up, tmp_path):
    save_model(tmp_path / "theirs")
    assert up({"other": ELSEWHERE})[0] == str(tmp_path / ".cache/self-hosted-ai/m")
    asked = (tmp_path / "log").read_text()
    assert "--endpoint-url https://s3.example.com --profile me s3 cp s3://theirs/m/SAVED.json -" in asked


def test_nothing_is_copied_out_of_amazon_and_a_rented_machine_uses_only_that(up, tmp_path):
    save_model(tmp_path / "ours")
    save_model(tmp_path / "theirs")
    assert up({"s3": AMAZON})[0] == "original"
    assert up({"other": ELSEWHERE}, rented=True)[0] == "original"
    assert "aws" not in (tmp_path / "log").read_text()
    assert "s3 cp" not in (tmp_path / "log").read_text()
