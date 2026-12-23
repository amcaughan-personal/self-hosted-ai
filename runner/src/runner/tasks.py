"""A task is a folder with a task.toml: a prompt and the tools the model may use.

    description = "Write a one-line file."
    tools = ["write_file"]
    prompt = 'Write hi.txt containing "hi".'

The tools are the task's workspace: `list_files`, `read_file`, `write_file`
(runner/workspace.py). A task gets only the tools it lists; a new kind of tool is added here
on purpose, when a task needs it, never picked up by name from a library.

`{name}` in the prompt is filled from the values given when the task is run.
"""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from runner.workspace import Workspace

WORKSPACE_TOOLS = {"list_files", "read_file", "write_file"}


@dataclass
class Task:
    description: str
    prompt: str
    tools: list[str] = field(default_factory=list)


def load_task(directory: Path) -> Task:
    spec = tomllib.loads((directory / "task.toml").read_text())
    return Task(description=spec.get("description", ""), prompt=spec["prompt"], tools=spec.get("tools", []))


def render_prompt(task: Task, values: dict[str, str]) -> str:
    try:
        return task.prompt.format_map(values)
    except KeyError as missing:
        raise ValueError(f"the prompt needs a value for {missing}: add --var {missing.args[0]}=...") from None


def load_tools(task: Task, workspace: Workspace | None) -> list[Any]:
    unknown = set(task.tools) - WORKSPACE_TOOLS
    if unknown:
        raise ValueError(f"unknown tools: {', '.join(sorted(unknown))}")
    if task.tools and workspace is None:
        raise ValueError("this task's tools need a workspace: add --workspace s3://... or a folder")
    return [workspace.tools()[name] for name in task.tools] if workspace else []
