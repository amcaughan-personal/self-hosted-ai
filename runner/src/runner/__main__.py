"""Run one task with one model:

    ai run-task tasks/hello --model gpt-oss-20b --workspace s3://my-bucket/hello
    ai run-task tasks/hello --model gpt-oss-20b --on local --workspace ./work/hello

`ai` (connect/) turns --model and --on into the variables below; the runner itself knows nothing
about where models run. The model's text and its tool calls stream to the terminal as they happen;
a summary (tokens, tool calls) follows. The exit code is 0 when the model finished its turn, 1
otherwise.

Configuration (environment variables):
- `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`: the model, on any server that speaks the
  OpenAI chat API
- `AI_PRICE`: optional, dollars per million tokens, as JSON: {"input": 1, "output": 3}
- AWS credentials and `AWS_REGION`, for S3 workspaces
"""

import argparse
import json
import os
import sys
from pathlib import Path

from strands import Agent

from runner.model import connected_model
from runner.tasks import load_task, load_tools, render_prompt
from runner.workspace import Workspace


def main() -> None:
    parser = argparse.ArgumentParser(prog="run-task", description="Run one task with one model.")
    parser.add_argument("task", type=Path, help="a task folder, containing task.toml")
    parser.add_argument(
        "--workspace", help="the folder the task's tools work in: s3://bucket/prefix or a path"
    )
    parser.add_argument("--var", action="append", default=[], metavar="NAME=VALUE", help="a prompt value")
    args = parser.parse_args()

    task = load_task(args.task)
    values = dict(var.split("=", 1) for var in args.var)
    workspace = Workspace(args.workspace) if args.workspace else None

    agent = Agent(model=connected_model(), tools=load_tools(task, workspace))
    result = agent(render_prompt(task, values))

    usage = result.metrics.accumulated_usage
    calls = {name: m.call_count for name, m in result.metrics.tool_metrics.items()}
    print(f"\n--- model {os.environ['OPENAI_MODEL']}: stopped with {result.stop_reason}")
    print(f"--- tokens: {usage['inputTokens']} in, {usage['outputTokens']} out")
    if price := json.loads(os.environ.get("AI_PRICE", "null")):  # dollars per million tokens, from `ai`
        most = max(price["input"], price.get("cache_write", 0))  # keeping a prompt can cost more
        cost = (usage["inputTokens"] * most + usage["outputTokens"] * price["output"]) / 1e6
        print(f"--- cost: at most ${cost:.4f}")
    print(f"--- tool calls: {calls or 'none'}")
    sys.exit(0 if result.stop_reason == "end_turn" else 1)


if __name__ == "__main__":
    main()
