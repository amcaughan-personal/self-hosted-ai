from pathlib import Path

import pytest
import yaml
from strands.models.bedrock import BedrockModel
from strands.models.openai import OpenAIModel

from runner.models import build_model
from runner.tasks import Task, load_task, load_tools, render_prompt
from runner.workspace import MAX_BYTES, Workspace

REPO = Path(__file__).parents[2]

MODELS = {
    "claude": {"provider": "bedrock", "model_id": "us.anthropic.claude-opus-5-5", "region": "us-east-2"},
    "laptop": {"provider": "openai-compatible", "base_url": "http://localhost:11434/v1", "model_id": "m"},
    "hosted": {
        "provider": "openai-compatible",
        "base_url": "https://api.example.com/v1",
        "model_id": "m",
        "api_key_env": "EXAMPLE_KEY",
    },
}


def test_the_provider_decides_the_model_class(monkeypatch):
    monkeypatch.setenv("EXAMPLE_KEY", "secret")
    assert isinstance(build_model("claude", MODELS), BedrockModel)
    assert isinstance(build_model("laptop", MODELS), OpenAIModel)
    assert isinstance(build_model("hosted", MODELS), OpenAIModel)


def test_unknown_model_or_provider_is_an_error():
    with pytest.raises(ValueError, match="no model 'gpt'"):
        build_model("gpt", MODELS)
    with pytest.raises(ValueError, match="unknown provider 'azure'"):
        build_model("x", {"x": {"provider": "azure"}})


def test_prompt_values_are_filled_and_missing_ones_named():
    task = Task(description="", prompt="summarise {file}")
    assert render_prompt(task, {"file": "a.md"}) == "summarise a.md"
    with pytest.raises(ValueError, match="--var file="):
        render_prompt(task, {})


def test_a_task_gets_only_the_tools_it_lists(tmp_path):
    workspace = Workspace(str(tmp_path))
    tools = load_tools(Task(description="", prompt="", tools=["read_file"]), workspace)
    assert [t.tool_name for t in tools] == ["read_file"]
    with pytest.raises(ValueError, match="unknown tools: shell"):
        load_tools(Task(description="", prompt="", tools=["shell"]), workspace)
    with pytest.raises(ValueError, match="need a workspace"):
        load_tools(Task(description="", prompt="", tools=["read_file"]), None)


def test_local_workspace_reads_writes_and_lists(tmp_path):
    workspace = Workspace(str(tmp_path / "ws"))
    workspace.write("notes/a.md", "hello")
    assert workspace.read("notes/a.md") == "hello"
    assert workspace.list() == ["notes/a.md"]


class FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body):
        self.objects[(Bucket, Key)] = Body

    def get_object(self, Bucket, Key):
        import io

        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}


def test_s3_workspace_keeps_everything_under_its_prefix():
    s3 = FakeS3()
    workspace = Workspace("s3://bucket/runs/r1/", s3_client=s3)
    workspace.write("./out/hi.txt", "hi")
    assert list(s3.objects) == [("bucket", "runs/r1/out/hi.txt")]
    assert workspace.read("out/hi.txt") == "hi"


@pytest.mark.parametrize(
    "path", ["/etc/passwd", "../other-run/x", "a/../../x", "", "a\\..\\x", "a\0b", "s3://bucket/x/../y"]
)
def test_paths_that_leave_the_workspace_are_refused(tmp_path, path):
    s3_workspace = Workspace("s3://bucket/runs/r1", s3_client=FakeS3())
    local_workspace = Workspace(str(tmp_path / "ws"))
    for workspace in (s3_workspace, local_workspace):
        with pytest.raises(ValueError):
            workspace.write(path, "x")


def test_local_symlinks_out_of_the_workspace_are_refused(tmp_path):
    (tmp_path / "secret.txt").write_text("secret")
    workspace = Workspace(str(tmp_path / "ws"))
    (tmp_path / "ws" / "link.txt").symlink_to(tmp_path / "secret.txt")
    with pytest.raises(ValueError, match="not a path inside"):
        workspace.read("link.txt")


def test_oversized_reads_and_writes_are_refused(tmp_path):
    workspace = Workspace(str(tmp_path))
    with pytest.raises(ValueError, match="more than"):
        workspace.write("big.txt", "x" * (MAX_BYTES + 1))
    (tmp_path / "big.txt").write_text("x" * (MAX_BYTES + 1))
    with pytest.raises(ValueError, match="larger than"):
        workspace.read("big.txt")


def test_repo_tasks_and_models_load(tmp_path):
    """Every task in tasks/ loads with its tools; every model in models.yaml builds."""
    for task_dir in (REPO / "tasks").iterdir():
        load_tools(load_task(task_dir), Workspace(str(tmp_path)))
    models = yaml.safe_load((REPO / "models.yaml").read_text())
    for name, entry in models.items():
        if entry.get("provider") == "bedrock":
            entry.setdefault("region", "us-east-2")
        assert build_model(name, models)
