"""The `ai` command: start any agent on any model. `ai help` (HELP below) says how."""

import argparse
import os
import sys
from pathlib import Path
from typing import Any, NoReturn

from connect.agents import launch
from connect.catalog import load_catalog, resolve

REPO_CATALOG = Path(__file__).parents[3] / "models.yaml"

HELP = """\
ai: start any AI agent on any model, wherever the model runs.

Usage:
  ai <agent> --model <name> [--on <backend>] [the agent's own arguments]
  ai models        list the models, and the backends each is on
  ai help          show this

Options:
  --model <name>   which model
  --on <backend>   where to run it (default: the first backend listed for the model)

Agents:
  opencode         a coding agent for the folder you're in; it can edit files and run commands
  run-task         runs one task folder, with only the tools the task lists
  <any command>    gets the model as $OPENAI_BASE_URL, $OPENAI_API_KEY and $OPENAI_MODEL
  For an agent's own options: ai <agent> --help

Examples:
  ai opencode --model kimi-k3.1                          open it in this folder
  ai opencode --model kimi-k3.1 --continue               carry on with the last session
  ai opencode run "explain this repo" --model glm-5      ask one thing and exit
  ai run-task tasks/hello --model gpt-oss-20b --on laptop --workspace ./work/hello

Models:
{models}

Backends:
{backends}

If it doesn't work:
  "No AWS credentials", or an expired key    sign in to AWS again, then rerun
  can't connect to the laptop backend        start its server: servers/ollama.sh up

Models and backends are defined in {path}
(set MODELS_FILE to use another file).
"""


def main() -> None:
    # No abbreviations and no built-in --help, so that agents get their own options untouched.
    parser = argparse.ArgumentParser(prog="ai", usage=argparse.SUPPRESS, allow_abbrev=False, add_help=False)
    parser.add_argument("--model")
    parser.add_argument("--on")
    args, command = parser.parse_known_args()

    path = Path(os.environ.get("MODELS_FILE", REPO_CATALOG))
    catalog = load_catalog(path)
    if not command or command[0] in ("help", "-h", "--help"):
        print(HELP.format(models=_models(catalog), backends=_backends(catalog), path=path), end="")
        return
    if command == ["models"]:
        print(_models(catalog))
        return
    if not args.model:
        if command[-1] in ("-h", "--help", "--version"):
            _run(command, {})
        sys.exit(f"ai: which model? Add --model <name>:\n{_models(catalog)}")

    try:
        command, env = launch(command, resolve(catalog, args.model, args.on))
    except (ValueError, RuntimeError) as error:
        sys.exit(f"ai: {error}")
    _run(command, env)


def _run(command: list[str], env: dict[str, str]) -> NoReturn:
    try:
        os.execvpe(command[0], command, os.environ | env)
    except FileNotFoundError:
        sys.exit(f"ai: {command[0]} isn't installed (`ai help` says how to use ai)")


def _models(catalog: dict[str, Any]) -> str:
    return "\n".join(f"  {name:18} {', '.join(model['ids'])}" for name, model in catalog["models"].items())


def _backends(catalog: dict[str, Any]) -> str:
    return "\n".join(f"  {name:18} {backend['base_url']}" for name, backend in catalog["backends"].items())


if __name__ == "__main__":
    main()
