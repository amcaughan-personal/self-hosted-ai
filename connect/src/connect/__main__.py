"""The `ai` command: start any agent on any model. `ai help` (HELP below) says how."""

import argparse
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any, NoReturn

import yaml

from connect import ec2, image, local, menu, speech, video, writer
from connect.agents import launch
from connect.catalog import Connection, load_catalog, makes, places, resolve, served
from connect.drill import connections, drill, find_tasks
from connect.serving import saved, serving

REPO = Path(__file__).parents[3]
PLACES = {"ec2": ec2, "local": local}  # the backends that this can start

HELP = """\
ai: start any AI agent on any model, wherever the model runs.

Usage:
  ai <agent> --model <name> [--on <backend>] [the agent's own arguments]
  ai menu          choose what to make, and the model, from lists
  ai models        list the models, and the backends each is on
  ai image <what>  make a picture
  ai speech <text> read something aloud
  ai video <what>  make a short video
  ai ec2           run one of our own models on a rented GPU machine: `ai ec2 help`
  ai local         run a model on this computer: `ai local help`
  ai drill         run the same checked tasks on every model and backend, and compare
  ai help          show this

Options:
  --model <name>   which model (default: one that's running, if it makes this kind of thing)
  --on <backend>   where to run it (default: the first backend listed for the model). If that's ec2
                   or local and it isn't running there, this offers to start it

Agents:
  opencode         a coding agent for the folder you're in; it can edit files and run commands
  run-task         runs one task folder, with only the tools the task lists
  <any command>    gets the model as $OPENAI_BASE_URL, $OPENAI_API_KEY and $OPENAI_MODEL
  For an agent's own options: ai <agent> --help

Examples:
  ai opencode --model kimi-k3.1                          open it in this folder
  ai opencode --model kimi-k3.1 --continue               carry on with the last session
  ai opencode run "explain this repo" --model glm-5      ask one thing and exit
  ai run-task tasks/hello --model gpt-oss-20b --on local --workspace ./work/hello

Images:
  ai image "a red fox in snow" [--model <name>] [--on <backend>]
    --out <folder>        where to save it (default: {output}/<model>)
    --set <name>=<value>  change one of the model's settings, for this picture. Repeat for more
    --count <n>           make several
    --from <picture>      change this one: "make the jacket red". `last` is the last one made
    --size <w>x<h>        default: 1024x1024, or the picture's shape
    --seed <n>            the same seed, prompt and model make the same picture again. It's
                          in each file's name, and nothing is overwritten

Speech:
  ai speech "Good morning." [--model <name>] [--on <backend>]
    --voice <description>  "an old sailor, gruff and slow". Without it, the model picks one
    --like <recording>     copy the voice in a WAV or MP3, such as one made earlier
    --file <path>          read a text file instead
    --out, --set, --count, --seed    as for images

Video:
  ai video "a red fox running through snow" [--model <name>] [--on <backend>]
    --from <picture>       begin with a picture, or `last`: the last one from `ai image`
    --size <w>x<h>        default: the picture's shape, or the model's own size
    --seconds <n>         default: the model's own
    --plan <prompt>       for a model with a `writer`: use this, not one it writes
    --out, --set, --count, --seed    as for images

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
  can't connect to the local backend         start one: ai local up <model>
  can't connect to the ec2 backend           rent a machine: ai ec2 up <model> (from $0.80 an hour)

Each model has a folder in {path}/models, whose README explains it.
Backends are in config.yaml beside it, plus your own in ~/.config/ai/config.yaml.
Set AI_CONFIG to use another folder with those two instead.

Your settings, also in ~/.config/ai/config.yaml:
  output: <folder>     where pictures, speech and videos are saved
"""


def main() -> None:
    path, own = REPO, Path.home() / ".config/ai/config.yaml"
    if "AI_CONFIG" in os.environ:
        path, own = Path(os.environ["AI_CONFIG"]), None
    catalog = load_catalog(path, own)
    output = Path(catalog.get("output", "~/ai-output")).expanduser()
    if sys.argv[1:] in (["menu"], ["--menu"]):
        try:
            sys.argv[1:] = menu.choose(catalog, output) or sys.exit()
        except ValueError as error:
            sys.exit(f"ai: {error}")
    if sys.argv[1:2] in (["ec2"], ["local"]):  # before anything reads its arguments: some are an agent's
        sys.exit(PLACES[sys.argv[1]].main(catalog, sys.argv[2:]))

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
    makers = {"image": _image, "speech": _speech, "video": _video}
    if make := makers.get(command[0]):
        try:
            sys.exit(make(catalog, args.model, args.on, command[1:], output))
        except (ValueError, RuntimeError, OSError) as error:
            sys.exit(f"ai: {error}")
    if not args.model:
        if command[-1] in ("-h", "--help", "--version"):
            _run(command, {})
        text = (found for found in _running(catalog, args.on) if makes(catalog, found[0]) == "text")
        args.model, args.on = next(text, (None, args.on))
    if not args.model:
        sys.exit(f"ai: which model? Add --model <name>:\n{_models(catalog)}")

    if (made := makes(catalog, args.model)) != "text":
        command = "image" if made == "images" else made
        sys.exit(f'ai: {args.model} makes {made}: ai {command} "..." --model {args.model}')
    try:
        connection = resolve(catalog, args.model, args.on)
        _start_if_needed(catalog, connection, command)
        command, env = launch(command, connection)
    except (ValueError, RuntimeError) as error:
        sys.exit(f"ai: {error}")
    if shutil.which(command[0]):
        print(
            f"ai: {args.model} on {connection.backend} ({connection.base_url})", file=sys.stderr, flush=True
        )
    _run(command, env)


def _start_if_needed(catalog: dict[str, Any], connection: Connection, command: list[str]) -> None:
    """If the model isn't running in a place that this can start, offer to, and run the command
    there. Only a person can agree: a script has to start it itself."""
    model, backend = connection.model, connection.backend
    if backend not in PLACES or connection.model_id in served(connection.base_url):
        return
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError(f"{model} isn't running on {backend}: ai {backend} up {model}")
    try:
        sys.exit(PLACES[backend].offer(catalog, model, command))
    except KeyboardInterrupt:
        sys.exit(130)


def _run(command: list[str], env: dict[str, str]) -> NoReturn:
    try:
        os.execvpe(command[0], command, os.environ | env)
    except FileNotFoundError:
        sys.exit(f"ai: {command[0]} isn't installed (`ai help` says how to use ai)")


def _image(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> int:
    parser = _file_parser("image")
    parser.add_argument("prompt")
    parser.add_argument("--from", dest="start")
    parser.add_argument("--size")
    args = parser.parse_args(arguments)
    args.start = _picture(args.start, output)
    model, backend = _choose(catalog, "images", model, backend, args.start)
    connection = _maker(catalog, "images", model, backend, ["image", *arguments], args.set)
    folder = args.out or output / connection.model
    what = "a picture" if args.count == 1 else f"{args.count} pictures"
    print(f"Making {what} with {connection.model} on {connection.backend}...", file=sys.stderr)
    _show(image.make(connection, args.prompt, folder, args.start, args.size, args.count, args.seed), folder)
    return 0


def _speech(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> int:
    parser = _file_parser("speech")
    parser.add_argument("text", nargs="?")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--voice")
    parser.add_argument("--like", type=Path)
    args = parser.parse_args(arguments)
    if bool(args.text) == bool(args.file):
        raise ValueError('what should it say? ai speech "<text>", or --file <path>')
    text = args.text or args.file.read_text().strip()
    if args.like and not args.like.is_file():  # before renting a machine for it
        raise ValueError(f"no recording at {args.like}")
    model, backend = _choose(catalog, "speech", model, backend)
    connection = _maker(catalog, "speech", model, backend, ["speech", *arguments], args.set)
    folder = args.out or output / connection.model
    parts = len(speech.pieces(text))
    long = f", in {parts} parts" if parts > 1 else ""
    print(f"Speaking with {connection.model} on {connection.backend}{long}...", file=sys.stderr)
    made = speech.make(connection, text, folder, args.voice, args.like, args.count, args.seed)
    _show(made, folder, lambda path: f", plays for {speech.seconds(path):.0f} s")
    return 0


def _video(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> int:
    parser = _file_parser("video")
    parser.add_argument("prompt")
    parser.add_argument("--from", dest="start")
    parser.add_argument("--size")
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--plan")
    args = parser.parse_args(arguments)
    args.start = _picture(args.start, output)
    model, backend = _choose(catalog, "video", model, backend, args.start)
    if not args.plan and "writer" in catalog["models"].get(model, {}):  # before renting a machine for it
        args.plan = _plan(catalog, model, args.prompt, args.seconds, args.start)
        arguments = [*arguments, "--plan", args.plan]
    connection = _maker(catalog, "video", model, backend, ["video", *arguments], args.set)
    asked = {"size": args.size, "seconds": args.seconds}
    settings = connection.settings | {name: value for name, value in asked.items() if value}
    if args.seconds and "num_frames" in settings:  # for a model that has to be told both
        settings["num_frames"] = args.seconds * settings["fps"] + 1
    if args.start and not args.size and "size" in settings:
        settings["size"] = video.size_like(args.start, settings["size"])
    connection = replace(connection, settings=settings)
    folder = args.out or output / connection.model
    what = "a video" if args.count == 1 else f"{args.count} videos"
    how = ", ".join(f"{settings[n]}{unit}" for n, unit in (("seconds", " s"), ("size", "")) if n in settings)
    print(f"Making {what} with {connection.model} on {connection.backend}, {how}...", file=sys.stderr)
    print("  Each can take several minutes.", file=sys.stderr)
    _show(video.make(connection, args.prompt, folder, args.start, args.count, args.seed, args.plan), folder)
    return 0


def _plan(catalog: dict[str, Any], model: str, idea: str, seconds: int | None, start: Path | None) -> str:
    """The prompt that this video model needs, written by the text model it names."""
    entry = catalog["models"][model]
    connection = resolve(catalog, entry["writer"])
    rules = (entry["folder"] / "prompt.md").read_text()
    print(f"Planning the scene with {connection.model} on {connection.backend}...", file=sys.stderr)
    return writer.write(connection, rules, idea, seconds or entry["settings"]["seconds"], start)


def _choose(
    catalog: dict[str, Any], kind: str, model: str | None, backend: str | None, start: Path | None = None
) -> tuple[str, str | None]:
    """The model asked for, or else one that's running, or else the default. With `start`, one that can
    start from a picture. Complains about what can't work before anything is rented for it."""
    can = {n: e.get("from_picture") for n, e in catalog["models"].items() if makes(catalog, n) == kind}
    if start and not start.is_file():
        raise ValueError(f"no picture at {start}")
    able = [name for name, answer in can.items() if (answer if start else answer != "only")]
    if model:
        if model in can and model not in able:
            if not start:
                raise ValueError(f"{model} changes a picture: add --from <picture>")
            raise ValueError(f"{model} can't start from a picture (these can: {', '.join(able)})")
        return model, backend
    for name, place in _running(catalog, backend):
        if name in able:
            return name, place
    if not able:
        raise ValueError(f"no model here makes {kind}" + (" from a picture" if start else ""))
    # One made for changing pictures, over one that also can.
    return next((name for name in able if can[name] == "only"), able[0]), backend


def _running(catalog: dict[str, Any], backend: str | None) -> Iterator[tuple[str, str]]:
    """The models that are running in the places this can start, and where: those connected first."""
    look = [place for place in PLACES if backend in (None, place) and place in catalog["backends"]]
    for place in look:
        found = served(catalog["backends"][place]["base_url"])
        yield from ((n, place) for n in catalog["models"] if places(catalog, n).get(place) in found)
    if "ec2" in look and (name := ec2.running()) in catalog["models"]:
        yield name, "ec2"


def _picture(name: str | None, output: Path) -> Path | None:
    """The picture that --from names. `last` is the newest one that was made."""
    if name != "last":
        return Path(name) if name else None
    made = max(output.glob("*/*.png"), key=lambda path: path.stat().st_mtime, default=None)
    if not made:
        raise ValueError(f"there's no last picture in {output}")
    return made


def _file_parser(command: str) -> argparse.ArgumentParser:
    """The options that `ai image`, `ai speech` and `ai video` share."""
    parser = argparse.ArgumentParser(
        prog=f"ai {command}", usage=f'ai {command} "<what>" [options] (see `ai help`)'
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--set", action="append", default=[], metavar="<name>=<value>")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--seed", type=int)
    return parser


def _maker(
    catalog: dict[str, Any],
    kind: str,
    model: str,
    backend: str | None,
    command: list[str],
    changes: list[str],
) -> Connection:
    """A model that makes this kind of thing, running."""
    if makes(catalog, model) != kind:
        raise ValueError(f"{model} doesn't make {kind}")
    connection = resolve(catalog, model, backend)
    connection = replace(connection, settings=connection.settings | _settings(changes))
    _start_if_needed(catalog, connection, command)
    return connection


def _show(made: Iterator[Path], folder: Path, about: Callable[[Path], str] = lambda _: "") -> None:
    """Only the files go to stdout, so that scripts can use them."""
    began = time.time()
    for path in made:
        print(path.resolve(), flush=True)
        print(f"  took {time.time() - began:.0f} s{about(path)}", file=sys.stderr)
        began = time.time()
    if shutil.which("wslpath"):
        windows = subprocess.run(["wslpath", "-w", folder.resolve()], capture_output=True, text=True)
        print(f"In Windows: {windows.stdout.strip()}", file=sys.stderr)


def _settings(changes: list[str]) -> dict[str, Any]:
    """What --set asks for. Values are read as in model.yaml, so 4 is a number."""
    settings = {}
    for change in changes:
        name, equals, value = change.partition("=")
        if not name or not equals:
            raise ValueError(f"--set {change}: write it as <name>=<value>")
        if name in ("model", "prompt", "size", "seed", "input"):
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
        found = {place: "" for place in places(catalog, name)}
        if "serve" in model:
            found["ec2"] = f" ({ec2.price(name, model['serve'])})"
        line = f"  {name:{width}} {', '.join(place + cost for place, cost in found.items())}"
        made = {"images": "  makes pictures", "speech": "  speaks", "video": "  makes videos"}.get(
            makes(catalog, name), ""
        )
        about = f": {model['about']}" if "about" in model else ""
        lines.append((line + (made + about if made else about.replace(": ", "  ", 1))).rstrip())
    return "\n".join(lines)


def _backends(catalog: dict[str, Any]) -> str:
    return "\n".join(f"  {name:18} {backend['base_url']}" for name, backend in catalog["backends"].items())


if __name__ == "__main__":
    main()
