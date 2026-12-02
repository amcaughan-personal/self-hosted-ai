"""Run one task with one model:

    run-task tasks/hello --model claude --workspace s3://my-bucket/hello
    run-task tasks/hello --model laptop --workspace ./work/hello

The model's text and its tool calls stream to the terminal as they happen; a summary (tokens,
tool calls) follows. The exit code is 0 when the model finished its turn, 1 otherwise.

Configuration (environment variables):
- `MODELS_FILE`: the models file (default: `models.yaml`)
- AWS credentials and `AWS_REGION`, for Bedrock models and S3 workspaces
"""

import argparse
import os
import sys
from pathlib import Path

from strands import Agent

from runner.models import build_model, load_models
from runner.tasks import load_task, load_tools, render_prompt
from runner.workspace import Workspace


def main() -> None:
    parser = argparse.ArgumentParser(prog="run-task", description="Run one task with one model.")
    parser.add_argument("task", type=Path, help="a task folder, containing task.yaml")
    parser.add_argument("--model", required=True, help="a name from models.yaml")
    parser.add_argument(
        "--workspace", help="the folder the task's tools work in: s3://bucket/prefix or a path"
    )
    parser.add_argument("--var", action="append", default=[], metavar="NAME=VALUE", help="a prompt value")
    args = parser.parse_args()

    task = load_task(args.task)
    values = dict(var.split("=", 1) for var in args.var)
    model = build_model(args.model, load_models(Path(os.environ.get("MODELS_FILE", "models.yaml"))))

    workspace = Workspace(args.workspace) if args.workspace else None

    agent = Agent(model=model, tools=load_tools(task, workspace))
    result = agent(render_prompt(task, values))

    usage = result.metrics.accumulated_usage
    calls = {name: m.call_count for name, m in result.metrics.tool_metrics.items()}
    print(f"\n--- model {args.model}: stopped with {result.stop_reason}")
    print(f"--- tokens: {usage['inputTokens']} in, {usage['outputTokens']} out")
    print(f"--- tool calls: {calls or 'none'}")
    sys.exit(0 if result.stop_reason == "end_turn" else 1)


if __name__ == "__main__":
    main()
