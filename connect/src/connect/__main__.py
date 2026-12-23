"""The `ai` command: start any agent on any model. `ai help` (HELP below) says how."""

import argparse
import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, NoReturn

import yaml

from connect.agents import launch
from connect.catalog import load_catalog, makes_images, resolve
from connect.drill import connections, drill, find_tasks
from connect.gpu import main as gpu
from connect.gpu import price
from connect.image import make
from connect.serving import saved, serving

REPO = Path(__file__).parents[3]

HELP = """\
ai: start any AI agent on any model, wherever the model runs.

Usage:
  ai <agent> --model <name> [--on <backend>] [the agent's own arguments]
  ai models        list the models, and the backends each is on
  ai image <what>  make a picture, and save it in the folder you're in
  ai gpu           rent a GPU machine for one of our own models: `ai gpu help`
  ai drill         run the same checked tasks on every model and backend, and compare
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

Images:
  ai image "a red fox in snow" [--model <name>] [--on <backend>]
    --out <folder>        where to save it (default: {output}/<model>)
    --set <name>=<value>  change one of the model's settings, for this picture. Repeat for more
    --count <n>           make several
    --size <w>x<h>        default: 1024x1024
    --seed <n>            the same seed, prompt and model make the same picture again. It's
                          in each file's name, and nothing is overwritten

The drill:
  ai drill [task...] [--model <name>] [--on <backend>]    default: every task, everywhere
    --agent opencode      drill OpenCode instead of run-task
    --times <n>           run each task n times: models don't give the same answer every time
    --timeout <seconds>   how long one run may take (default: 600)
  Uses the tasks in tasks/ that say what they should produce. Backends that don't answer are
  skipped. Exits with 1 if anything failed, or if there was nothing to run.

Models:
{models}

Backends:
{backends}

If it doesn't work:
  "No AWS credentials", or an expired key    sign in to AWS again, then rerun
  can't connect to the laptop backend        start its server: servers/ollama.sh up
  can't connect to the gpu backend           rent a machine: ai gpu up <model> (from $0.80 an hour)

Models and backends are defined in {path},
plus your own in ~/.config/ai/config.yaml. Set MODELS_FILE to use one other file instead.

Your settings, also in ~/.config/ai/config.yaml:
  output: <folder>     where pictures are saved
"""


def main() -> None:
    path, own = REPO / "models.yaml", Path.home() / ".config/ai/config.yaml"
    if "MODELS_FILE" in os.environ:
        path, own = Path(os.environ["MODELS_FILE"]), None
    catalog = load_catalog(path, own)
    output = Path(catalog.get("output", "~/ai-output")).expanduser()
    if sys.argv[1:2] == ["gpu"]:  # before anything else reads its arguments: some are an agent's
        sys.exit(gpu(catalog, sys.argv[2:]))

    # No abbreviations and no built-in --help, so that agents get their own options untouched.
    parser = argparse.ArgumentParser(prog="ai", usage=argparse.SUPPRESS, allow_abbrev=False, add_help=False)
    parser.add_argument("--model")
    parser.add_argument("--on")
    args, command = parser.parse_known_args()

    if not command or command[0] in ("help", "-h", "--help"):
        lists = {"models": _models(catalog), "backends": _backends(catalog)}
        print(HELP.format(**lists, path=path, output=output), end="")
        return
    if command == ["models"]:
        print(_models(catalog))
        return
    if command[0] in ("serving", "saved"):  # for the scripts in servers/, so not in the help
        try:
            print(serving(catalog, *command[1:]) if command[0] == "serving" else saved(catalog))
        except ValueError as error:
            sys.exit(f"ai: {error}")
        return
    if command[0] == "drill":
        sys.exit(_drill(catalog, args.model, args.on, command[1:]))
    if command[0] == "image":
        sys.exit(_image(catalog, args.model, args.on, command[1:], output))
    if not args.model:
        if command[-1] in ("-h", "--help", "--version"):
            _run(command, {})
        sys.exit(f"ai: which model? Add --model <name>:\n{_models(catalog)}")

    if makes_images(catalog, args.model):
        sys.exit(f'ai: {args.model} makes images: ai image "..." --model {args.model}')
    try:
        connection = resolve(catalog, args.model, args.on)
        command, env = launch(command, connection)
    except (ValueError, RuntimeError) as error:
        sys.exit(f"ai: {error}")
    if shutil.which(command[0]):
        print(
            f"ai: {args.model} on {connection.backend} ({connection.base_url})", file=sys.stderr, flush=True
        )
    _run(command, env)


def _run(command: list[str], env: dict[str, str]) -> NoReturn:
    try:
        os.execvpe(command[0], command, os.environ | env)
    except FileNotFoundError:
        sys.exit(f"ai: {command[0]} isn't installed (`ai help` says how to use ai)")


def _image(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> int:
    parser = argparse.ArgumentParser(prog="ai image", usage='ai image "<what>" [options] (see `ai help`)')
    parser.add_argument("prompt")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--set", action="append", default=[], metavar="<name>=<value>")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--size", default="1024x1024")
    parser.add_argument("--seed", type=int)
    args = parser.parse_args(arguments)
    model = model or next(name for name in catalog["models"] if makes_images(catalog, name))
    if not makes_images(catalog, model):
        sys.exit(f"ai: {model} doesn't make images")
    try:
        connection = resolve(catalog, model, backend)
        connection = replace(connection, settings=connection.settings | _settings(args.set))
        folder = args.out or output / model
        # Only the files go to stdout, so that scripts can use them.
        what = "a picture" if args.count == 1 else f"{args.count} pictures"
        print(f"Making {what} with {model} on {connection.backend}, {args.size}...", file=sys.stderr)
        began = time.time()
        for path in make(connection, args.prompt, folder, args.size, args.count, args.seed):
            print(path.resolve(), flush=True)
            print(f"  took {time.time() - began:.0f} s", file=sys.stderr)
            began = time.time()
        if shutil.which("wslpath"):
            windows = subprocess.run(["wslpath", "-w", folder.resolve()], capture_output=True, text=True)
            print(f"In Windows: {windows.stdout.strip()}", file=sys.stderr)
    except (ValueError, RuntimeError) as error:
        sys.exit(f"ai: {error}")
    return 0


def _settings(changes: list[str]) -> dict[str, Any]:
    """What --set asks for. Values are read as in models.yaml, so 4 is a number."""
    settings = {}
    for change in changes:
        name, equals, value = change.partition("=")
        if not name or not equals:
            raise ValueError(f"--set {change}: write it as <name>=<value>")
        if name in ("model", "prompt", "size", "seed"):
            raise ValueError(f"--set can't change the {name}: it has its own place (see `ai help`)")
        try:
            settings[name] = yaml.safe_load(value)
        except yaml.YAMLError:
            raise ValueError(f"--set {change}: can't read that value") from None
    return settings


def _drill(catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ai drill", usage="ai drill [options] (see `ai help`)")
    parser.add_argument("tasks", nargs="*")
    parser.add_argument("--agent", choices=["run-task", "opencode"], default="run-task")
    parser.add_argument("--times", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args(arguments)
    if not shutil.which(args.agent):
        sys.exit(f"ai: {args.agent} isn't installed")
    try:
        tasks = find_tasks(REPO / "tasks", args.tasks)
    except ValueError as error:
        sys.exit(f"ai: {error}")

    ready, skipped = connections(catalog, model, backend)
    failed = 0
    for results in drill(args.agent, tasks * args.times, ready, args.timeout):
        passed = sum(not r.problem for r in results)
        failed += len(results) - passed
        first = results[0]
        seconds = sum(r.seconds for r in results)
        print(
            f"{first.model:18} {first.backend:10} {passed}/{len(results)} passed  {seconds:5.0f}s", flush=True
        )
        for r in results:
            if r.problem:
                print(f"    {r.task}: {r.problem}", flush=True)
    for reason in skipped:
        print(f"skipped  {reason}")
    return 1 if failed or not ready else 0


def _models(catalog: dict[str, Any]) -> str:
    width = max(len(name) for name in catalog["models"])
    lines = []
    for name, model in catalog["models"].items():
        line = f"  {name:{width}} {', '.join(model['ids'])}"
        if "gpu" in model["ids"] and "serve" in model:
            line += f" ({price(name, model['serve'])})"
        lines.append(line + ("  makes pictures" if makes_images(catalog, name) else ""))
    return "\n".join(lines)


def _backends(catalog: dict[str, Any]) -> str:
    return "\n".join(f"  {name:18} {backend['base_url']}" for name, backend in catalog["backends"].items())


if __name__ == "__main__":
    main()
