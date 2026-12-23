"""The container that runs a model, from its folder to `docker run`."""

import os
import re
import subprocess
from pathlib import Path

import pytest
from folders import write

from connect.catalog import load_catalog
from connect.serving import saved, serving

REPO = Path(__file__).parents[2]
CATALOG = load_catalog(REPO)
OWN = [name for name, model in CATALOG["models"].items() if "serve" in model]


@pytest.mark.parametrize("name", OWN)
def test_every_model_of_our_own_says_how_to_run_it(name):
    model = CATALOG["models"][name]
    assert re.fullmatch(r"[^@]+/[^@]+@[0-9a-f]{40}", model["source"])
    dockerfile = (REPO / "models" / name / "Dockerfile").read_text()
    assert re.search(r"^FROM \S+@sha256:[0-9a-f]{64}( AS build)?$", dockerfile, re.MULTILINE)
    assert (REPO / "servers" / f"{model['serve'].get('server', 'vllm')}.sh").exists()
    assert len(serving(CATALOG, name)) < 6000  # AWS takes 16 KB for everything a machine starts with


@pytest.mark.parametrize("copy", [False, True])
def test_the_container_is_started_with_what_the_model_says(tmp_path, copy):
    (tmp_path / "docker").write_text("""#!/bin/sh
[ "$1" != image ] || printf -- "--x\\na b\\n\\n"
[ "$1" != run ] || printf "%s\\n" "$@" >"$LOG"
[ "$1" != build ] || for last; do :; done; [ "$1" != build ] || cp "$last"/* "$BUILT"
""")
    (tmp_path / "built").mkdir()
    model = {"source": "a/b@c1", "serve": {"gpu_memory": 1}}
    write(tmp_path, {"models": {"painter": model, "writer": model | {"context": 9}}})
    for name in ("painter", "writer"):
        (tmp_path / "models" / name / "Dockerfile").write_text(f"FROM {name}-server")
    (tmp_path / "models/painter/extra.txt").write_text("more")
    (tmp_path / "models/painter/prompt.md").write_text("long" * 9999)
    (tmp_path / "curl").write_text("#!/bin/sh\n")
    for name in ("docker", "curl"):
        (tmp_path / name).chmod(0o755)
    env = os.environ | {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "AI_CONFIG": str(tmp_path),
        "LOG": str(tmp_path / "log"),
        "BUILT": str(tmp_path / "built"),
        "MODEL_DIR": str(tmp_path) if copy else "",
    }

    def up(name):
        subprocess.run([REPO / "servers" / "vllm.sh", "up", name], env=env, check=True)
        return "|".join((tmp_path / "log").read_text().splitlines())

    model = "/model" if copy else "a/b|--revision|c1"
    assert up("painter").endswith(f"|self-hosted-ai-vllm:painter|{model}|--x|a b|--served-model-name|painter")
    assert (tmp_path / "built/Dockerfile").read_text() == "FROM painter-server"
    assert (tmp_path / "built/extra.txt").read_text() == "more"
    assert not (tmp_path / "built/prompt.md").exists()  # AWS takes only 16 KB
    text = "--max-model-len|9|--enable-auto-tool-choice"
    assert up("writer").endswith(
        f"|self-hosted-ai-vllm:writer|{model}|--x|a b|--served-model-name|writer|{text}"
    )


def test_a_model_without_a_server_says_where_to_write_it(tmp_path):
    write(tmp_path, {"models": {"mine": {"source": "a/b@c1", "serve": {"gpu_memory": 1}}}})
    with pytest.raises(ValueError, match=f"write {tmp_path}/models/mine/Dockerfile"):
        serving(load_catalog(tmp_path), "mine")


def test_what_to_save_includes_the_archive_but_not_the_rest():
    lines = [line.split() for line in saved(CATALOG).splitlines()]
    storage = {name: kind for name, kind, _ in lines}
    assert storage["qwen4-35b"] == "ready"
    assert storage["deepseek-v4.1-flash"] == "frozen"
    assert "gpt-oss-20b" not in storage
