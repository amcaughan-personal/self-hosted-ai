from pathlib import Path

import pytest

from runner.model import ChatModel, connected_model
from runner.tasks import Task, load_task, load_tools, render_prompt
from runner.workspace import MAX_BYTES, Workspace

REPO = Path(__file__).parents[2]


def test_the_model_comes_only_from_the_connection(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://localhost:1/v1")
    monkeypatch.setenv("OPENAI_API_KEY", "none")
    monkeypatch.setenv("OPENAI_MODEL", "small:latest")
    assert connected_model().get_config()["model_id"] == "small:latest"
    monkeypatch.delenv("OPENAI_MODEL")
    with pytest.raises(SystemExit, match="OPENAI_MODEL not set"):
        connected_model()


def test_a_models_reasoning_is_sent_back_to_it():
    use = {"toolUse": {"toolUseId": "1", "name": "list_files", "input": {}}}
    thought = {"reasoningContent": {"reasoningText": {"text": "List them first."}}}
    formatted = ChatModel.format_request_messages(
        [
            {"role": "user", "content": [{"text": "What's here?"}]},
            {"role": "assistant", "content": [thought, use]},
            {"role": "user", "content": [{"toolResult": {"toolUseId": "1", "content": [{"text": "a"}]}}]},
            {"role": "assistant", "content": [{"text": "a"}]},
        ],
        system_prompt="Be brief.",
    )
    first, last = [m for m in formatted if m["role"] == "assistant"]
    assert (first["reasoning"], first["tool_calls"][0]["id"]) == ("List them first.", "1")
    assert "reasoning" not in last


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


def test_repo_tasks_load(tmp_path):
    """Every task in tasks/ loads with its tools."""
    for task_dir in (REPO / "tasks").iterdir():
        load_tools(load_task(task_dir), Workspace(str(tmp_path)))
