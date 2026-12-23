"""Starting models here, with a fake Docker and GPU: which server runs one, and that both use one address."""

import os
import shutil
import subprocess

import pytest
from folders import write

AI = shutil.which("ai")
FAKES = {
    "docker": '#!/bin/sh\necho "$*" >>"$STATE/log"\n',
    "curl": "#!/bin/sh\n",
    "nvidia-smi": '#!/bin/sh\n[ -n "$GPU" ] || exit 1\necho "$GPU"\n',
}
SERVE = {"run": {"source": "a/b@c1", "gpu_memory": 48}}
CATALOG = {
    "backends": {
        "local": {"base_url": "http://localhost:4321/v1"},
        "ec2": {"base_url": "http://localhost:1"},
    },
    "models": {
        "both": {"run": SERVE["run"] | {"ollama": "both:small"}},
        "big": SERVE,
        "elsewhere": {"hosted": {"bedrock": {"id": "x"}}},
        "listener": {"makes": "transcripts", "run": {"source": "a/b@c1", "gpu_memory": 0}},
    },
}


@pytest.fixture
def up(tmp_path):
    for name, content in FAKES.items():
        (tmp_path / name).write_text(content)
        (tmp_path / name).chmod(0o755)
    write(tmp_path, CATALOG)
    for name in ("both", "big", "listener"):
        (tmp_path / "models" / name / "Dockerfile").touch()

    def run(model, gpu=""):
        env = os.environ | {
            "XDG_STATE_HOME": str(tmp_path / "state"),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "AI_CONFIG": str(tmp_path),
            "STATE": str(tmp_path),
            "GPU": gpu,
        }
        (tmp_path / "log").write_text("")
        result = subprocess.run(
            [AI, "start", model, "--on", "local"], env=env, capture_output=True, text=True, timeout=20
        )
        return result, [
            line for line in (tmp_path / "log").read_text().splitlines() if line.startswith("run ")
        ]

    return run


def test_a_big_enough_gpu_runs_the_model_itself(up):
    result, [started] = up("both", gpu="49140\n8192")
    assert result.returncode == 0
    assert "self-hosted-ai:both" in started and "127.0.0.1:4321:8000" in started
    assert "--served-model-name both" in started
    assert up("big", gpu="49140")[1]


def test_otherwise_its_a_compressed_copy_if_there_is_one(up, tmp_path):
    for gpu in ("", "24564"):
        result, [started] = up("both", gpu)
        assert "ollama" in started and "127.0.0.1:4321:11434" in started
        assert "ai opencode --model both --on local" in result.stdout
        assert "ollama cp both:small both\n" in (tmp_path / "log").read_text()  # so it has the same name


def test_a_model_that_needs_no_gpu_runs_its_own_container(up):
    result, [started] = up("listener")
    assert started.endswith("-p 127.0.0.1:4321:8000 self-hosted-ai:listener")
    assert "ai transcribe recording.mp3 --model listener --on local" in result.stdout


def test_a_model_this_computer_cant_run_is_refused(up):
    for model, gpu, why in [
        ("big", "", "needs a GPU with 48 GB, which local doesn't have"),
        ("big", "24564", "which local doesn't have"),
        ("elsewhere", "49140", "isn't on 'local'"),
        ("missing", "", "no model 'missing'"),
    ]:
        result, started = up(model, gpu)
        assert why in result.stderr
        assert (result.returncode, started) == (1, [])
