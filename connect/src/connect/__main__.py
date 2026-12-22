"""Start any agent on any model:

    ai opencode --model kimi-k3.1
    ai opencode --model gpt-oss-20b --on laptop
    ai run-task tasks/hello --model gpt-oss-20b --workspace ./work/hello
    ai models

Everything but --model and --on is passed to the agent as it is. The agent can be any command: it
gets the connection as OPENAI_BASE_URL, OPENAI_API_KEY and OPENAI_MODEL.

The catalog is models.yaml in this repo, or the file named by MODELS_FILE.
"""

import argparse
import os
import sys
from pathlib import Path

from connect.agents import launch
from connect.catalog import load_catalog, resolve

REPO_CATALOG = Path(__file__).parents[3] / "models.yaml"


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="ai",
        usage="ai <agent> --model <name> [--on <backend>] [agent arguments...]\n       ai models",
        description="Start any agent on any model in models.yaml.",
        allow_abbrev=False,
        add_help=False,  # so `ai opencode --help` reaches the agent
    )
    parser.add_argument("--model")
    parser.add_argument("--on")
    args, command = parser.parse_known_args()
    if not command or command[0] in ("-h", "--help"):
        parser.print_help()
        sys.exit(0 if command else 2)

    catalog = load_catalog(Path(os.environ.get("MODELS_FILE", REPO_CATALOG)))
    if command == ["models"]:
        for name, model in catalog["models"].items():
            print(f"{name:20} {', '.join(model['ids'])}")
        return
    if not args.model:
        parser.error("--model is needed (`ai models` lists them)")

    try:
        command, env = launch(command, resolve(catalog, args.model, args.on))
    except (ValueError, RuntimeError) as error:
        sys.exit(f"ai: {error}")
    try:
        os.execvpe(command[0], command, os.environ | env)
    except FileNotFoundError:
        sys.exit(f"ai: {command[0]} isn't installed")


if __name__ == "__main__":
    main()
