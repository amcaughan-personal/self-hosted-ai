"""The `ai` command: start any agent on any model. `ai help` (help.py) says how."""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any, NoReturn

from connect import (
    control,
    help,
    image,
    lora,
    menu,
    music,
    small_agent,
    speech,
    storage,
    training,
    video,
    writer,
)
from connect.actions import ACTIONS, NAMES, Action, can, choose
from connect.agents import launch
from connect.catalog import Connection, full_name, load_catalog, makes, output_folder, served, short_name
from connect.drill import connections, drill, find_tasks
from connect.meter import metered
from connect.options import options, read, usual
from connect.place import ask
from connect.progress import working
from connect.serving import serving
from connect.session import Session
from connect.transcribe import transcribe
from connect.where import PLACES, resolve, running, so_far

REPO = Path(__file__).parents[3]


def main() -> None:
    path, own = REPO, Path.home() / ".config/ai/config.toml"
    if "AI_CONFIG" in os.environ:
        path, own = Path(os.environ["AI_CONFIG"]), None
    try:
        catalog = load_catalog(path, own)
    except ValueError as error:
        sys.exit(f"ai: {error}")
    output = output_folder(catalog)
    if sys.argv[1:] in ([], ["menu"]):
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            sys.exit(control.status(catalog))
        with working("Looking for what's running"):
            up = list(control.up(catalog))
        title = " and ".join(control.describe(catalog, each) for _, each in up) or "Nothing is running"
        sys.argv[1:] = menu.choose(catalog, up, title) or sys.exit(control.remind(catalog))
    commands = {"start": control.start, "exec": control.execute}
    if sys.argv[1:] and (run := commands.get(sys.argv[1])):
        sys.exit(run(catalog, sys.argv[2:]))
    if sys.argv[1:2] == ["train"]:
        sys.exit(_train(catalog, sys.argv[2:]))
    if sys.argv[1:] in (["stop"], ["status"]):
        sys.exit(control.stop(catalog) if sys.argv[1] == "stop" else control.status(catalog))
    if sys.argv[1:] and sys.argv[1] in PLACES:  # before anything reads its arguments: some are an agent's
        sys.exit(PLACES[sys.argv[1]].main(catalog, sys.argv[2:]))

    # No abbreviations and no built-in --help, so that agents get their own options untouched.
    parser = argparse.ArgumentParser(prog="ai", usage=argparse.SUPPRESS, allow_abbrev=False, add_help=False)
    parser.add_argument("--model")
    parser.add_argument("--on")
    parser.add_argument("--max-cost", type=float)
    args, command = parser.parse_known_args()
    args.model = args.model and full_name(catalog, args.model)

    if not command or command[0] in ("help", "-h", "--help"):
        if not command[1:]:
            print(help.HELP, end="")
            return
        if command[1] == "train":  # these explain themselves
            sys.exit(_train(catalog, ["--help"]))
        if command[1] in ("backup", "backups"):
            sys.exit(storage.save(catalog, ["--help"]))
        if command[1] in PLACES:
            sys.exit(PLACES[command[1]].main(catalog, ["help"]))
        try:
            print(help.about(catalog, command[1], path, output), end="")
        except ValueError as error:
            sys.exit(f"ai: {error}")
        return
    if command == ["models"]:
        print(help.models(catalog))
        return
    if command[0] in ("backup", "save"):
        sys.exit(storage.save(catalog, command[1:]))
    if command[0] in ("backups", "saved"):
        sys.exit(storage.saved(catalog))
    if command[0] == "serving":  # for the scripts in servers/, so not in the help
        try:
            print(serving(training.with_trainers(catalog), *command[1:]))
        except ValueError as error:
            sys.exit(f"ai: {error}")
        return
    if command[0] == "drill":
        sys.exit(_drill(catalog, args.model, args.on, command[1:]))
    if command[0] in help.COMMANDS and {"-h", "--help"} & set(command[1:]):
        print(help.about(catalog, command[0], path, output), end="")
        return
    if make := (MAKERS | {"session": _session, "transcribe": _transcribe}).get(command[0]):
        try:
            make(catalog, args.model, args.on, command[1:], output)
            control.remind(catalog)
            return
        except (ValueError, RuntimeError, OSError) as error:
            sys.exit(f"ai: {error}")
    if command[0] == "opencode" and not shutil.which("opencode"):
        if command[1:]:  # they mean nothing to another agent
            sys.exit("ai: OpenCode isn't installed. `ai agent` needs nothing, and can install it for you")
        print(
            "ai: OpenCode isn't installed, so this is our own small agent. It can install it", file=sys.stderr
        )
        command = ["agent"]
    if command[0] == "agent":
        command = [sys.executable, small_agent.__file__, *command[1:]]
    if not args.model:
        if command[-1] in ("-h", "--help", "--version"):
            _run(command, {})
        text = (found for found in running(catalog, args.on) if makes(catalog, found[0]) == "text")
        args.model, args.on = next(text, (None, args.on))
    if not args.model:
        sys.exit(f"ai: which model? Add --model <name>:\n{help.models(catalog)}")

    if (made := makes(catalog, args.model)) != "text":
        command = {"images": "image", "transcripts": "transcribe"}.get(made, made)
        sys.exit(f'ai: {args.model} makes {made}: ai {command} "..." --model {args.model}')
    try:
        connection = resolve(catalog, args.model, args.on)
        _start_if_needed(catalog, connection)
    except (ValueError, RuntimeError) as error:
        sys.exit(f"ai: {error}")
    if shutil.which(command[0]):
        print(
            f"ai: {args.model} on {connection.backend} ({connection.base_url})", file=sys.stderr, flush=True
        )
    if connection.price:
        sys.exit(_run_metered(command, connection, args.max_cost))
    if connection.backend in PLACES and so_far(connection.backend):
        sys.exit(_run_and_remind(catalog, *launch(command, connection)))
    _run(*launch(command, connection))


def _run_and_remind(catalog: dict[str, Any], command: list[str], env: dict[str, str]) -> int:
    """Run an agent on a machine that costs money, and say so when it ends."""
    # Ctrl-C is for the agent. (A handler, unlike SIG_IGN, isn't passed on to it.)
    signal.signal(signal.SIGINT, lambda *_: None)
    try:
        code = subprocess.run(command, env=os.environ | env).returncode
    except FileNotFoundError:
        sys.exit(f"ai: {command[0]} isn't installed (`ai help` says how to use ai)")
    control.remind(catalog)
    return code


def _run_metered(command: list[str], connection: Connection, limit: float | None) -> int:
    """Run an agent, and say what it cost. It's stopped if that reaches the limit."""
    # Ctrl-C is for the agent. (A handler, unlike SIG_IGN, isn't passed on to it.)
    signal.signal(signal.SIGINT, lambda *_: None)
    for stop in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(stop, lambda *_: sys.exit(1))
    with metered(connection, limit) as (use, meter):
        command, env = launch(command, use)
        try:
            agent = subprocess.Popen(command, env=os.environ | env)
        except FileNotFoundError:
            sys.exit(f"ai: {command[0]} isn't installed (`ai help` says how to use ai)")
        try:
            return agent.wait()
        finally:
            agent.terminate()
            print(f"ai: this session cost about ${meter.spent:.2f}", file=sys.stderr)
            if meter.is_over:
                print(f"ai: {meter.refusal}", file=sys.stderr)


def _start_if_needed(catalog: dict[str, Any], connection: Connection) -> None:
    """If the model isn't running in a place that this can start, offer to. Only a person can agree: a script
    has to start it itself."""
    model, backend = connection.model, connection.backend
    if backend not in PLACES or connection.model_id in served(connection.base_url):
        return
    is_a_person = sys.stdin.isatty() and sys.stderr.isatty()
    up = PLACES[backend].now(catalog)
    if not is_a_person and (not up or up.model != model):  # it isn't only that nothing is connected to it
        raise ValueError(f"{model} isn't running on {backend}: ai start {model} --on {backend}")
    try:
        if not control.bring_up(catalog, model, backend):
            sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)


def _run(command: list[str], env: dict[str, str]) -> NoReturn:
    try:
        os.execvpe(command[0], command, os.environ | env)
    except FileNotFoundError:
        sys.exit(f"ai: {command[0]} isn't installed (`ai help` says how to use ai)")


def _image(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> list[Path]:
    parser = _file_parser("image")
    parser.add_argument("prompt")
    parser.add_argument("--from", dest="start")
    parser.add_argument("--size")
    parser.add_argument("--lora")
    args = _parse(parser, catalog, "images", arguments)
    args.start = _picture(args.start, output)
    model, backend, action = choose(catalog, "images", model, backend, args.start, args.how)
    learned = lora.find(catalog, model, args.lora) if args.lora else None
    connection = _maker(catalog, action, model, backend, args.set)
    connection, args.prompt = _with_lora(connection, learned, args.prompt)
    folder = args.out or output / connection.model
    what = "a picture" if args.count == 1 else f"{args.count} pictures"
    print(
        f"Making {what} with {short_name(catalog, connection.model)} on {connection.backend}...",
        file=sys.stderr,
    )
    return _show(
        image.make(connection, args.prompt, folder, args.start, args.size, args.count, args.seed), folder
    )


def _with_lora(connection: Connection, learned: lora.Lora | None, prompt: str) -> tuple[Connection, str]:
    if not learned:
        return connection, prompt
    settings = connection.settings | {"lora": lora.send(connection, learned)}
    return replace(connection, settings=settings), f"{learned.begin} {prompt}".strip()


def _speech(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> list[Path]:
    parser = _file_parser("speech")
    parser.add_argument("text", nargs="?")
    parser.add_argument("--file", type=Path)
    parser.add_argument("--voice")
    parser.add_argument("--like", type=Path)
    args = _parse(parser, catalog, "speech", arguments)
    if bool(args.text) == bool(args.file):
        raise ValueError('what should it say? ai speech "<text>", or --file <path>')
    text = args.text or args.file.read_text().strip()
    model, backend, action = choose(catalog, "speech", model, backend, args.like, args.how)
    connection = _maker(catalog, action, model, backend, args.set)
    folder = args.out or output / connection.model
    parts = len(speech.pieces(text))
    long = f", in {parts} parts" if parts > 1 else ""
    print(
        f"Speaking with {short_name(catalog, connection.model)} on {connection.backend}{long}...",
        file=sys.stderr,
    )
    made = speech.make(connection, text, folder, args.voice, args.like, args.count, args.seed)
    return _show(made, folder, lambda path: f", plays for {speech.seconds(path):.0f} s")


def _music(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> list[Path]:
    parser = _file_parser("music")
    parser.add_argument("prompt")
    parser.add_argument("--lyrics", type=Path)
    parser.add_argument("--seconds", type=int)
    args = _parse(parser, catalog, "music", arguments)
    model, backend, action = choose(catalog, "music", model, backend, args.lyrics, args.how)
    lyrics = args.lyrics and args.lyrics.read_text().strip()
    connection = _maker(catalog, action, model, backend, args.set)
    if args.seconds:
        connection = replace(connection, settings=connection.settings | {"seconds": args.seconds})
    folder = args.out or output / connection.model
    print(
        f"Making music with {short_name(catalog, connection.model)} on {connection.backend}...",
        file=sys.stderr,
    )
    made = music.make(connection, args.prompt, folder, lyrics, args.count, args.seed)
    return _show(made, folder, lambda path: f", plays for {speech.seconds(path):.0f} s")


def _video(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> list[Path]:
    parser = _file_parser("video")
    parser.add_argument("prompt")
    parser.add_argument("--from", dest="start")
    parser.add_argument("--size")
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--plan")
    parser.add_argument("--lora")
    args = _parse(parser, catalog, "video", arguments)
    args.start = _picture(args.start, output)
    model, backend, action = choose(catalog, "video", model, backend, args.start, args.how)
    learned = lora.find(catalog, model, args.lora) if args.lora else None
    if not args.plan and "writer" in catalog["models"].get(model, {}).get(
        "prompt", {}
    ):  # before renting a machine for it
        args.plan = _plan(catalog, model, args.prompt, args.seconds, args.start)
    connection = _maker(catalog, action, model, backend, args.set)
    connection, args.prompt = _with_lora(connection, learned, args.prompt)
    if learned and args.plan:
        args.plan = f"{learned.begin} {args.plan}".strip()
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
    print(
        f"Making {what} with {short_name(catalog, connection.model)} on {connection.backend}, {how}...",
        file=sys.stderr,
    )
    print(f"  {can(catalog, model)[action.name] or 'Each can take several minutes'}", file=sys.stderr)
    return _show(
        video.make(connection, args.prompt, folder, args.start, args.count, args.seed, args.plan), folder
    )


def _transcribe(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], _: Path
) -> None:
    parser = argparse.ArgumentParser(
        prog="ai transcribe", usage="ai transcribe <recording> [options] (see `ai help transcribe`)"
    )
    parser.add_argument("recording", type=Path)
    parser.add_argument("--subtitles", action="store_true")
    parser.add_argument("--language")
    args = parser.parse_args(arguments)
    model, backend, action = choose(catalog, "transcripts", model, backend, args.recording)
    connection = _maker(catalog, action, model, backend, [])
    print(
        f"Listening with {short_name(catalog, connection.model)} on {connection.backend}...", file=sys.stderr
    )
    print(
        "  Without a GPU, that's about half as long as the recording, and at least 20 seconds",
        file=sys.stderr,
    )
    with working("Working on it"):
        text = transcribe(connection, args.recording, args.language, args.subtitles)
    print(text)


def _plan(catalog: dict[str, Any], model: str, idea: str, seconds: int | None, start: Path | None) -> str:
    """The prompt that this video model needs, written by the text model it names."""
    entry = catalog["models"][model]
    how = entry["prompt"]["writer"]
    connection = resolve(catalog, how["model"], how["backend"])
    rules = (entry["folder"] / how["rules"]).read_text()
    print(
        f"Planning the scene with {short_name(catalog, connection.model)} on {connection.backend}...",
        file=sys.stderr,
    )
    with working("Working on it"):
        return writer.write(connection, how, rules, idea, seconds or usual(entry)["seconds"], start)


def _picture(name: str | None, output: Path) -> Path | None:
    """The picture that --from names. `last` is the newest one that was made."""
    if name != "last":
        return Path(name) if name else None
    made = max(output.glob("*/*.png"), key=lambda path: path.stat().st_mtime, default=None)
    if not made:
        raise ValueError(f"there's no last picture in {output}")
    return made


def _file_parser(command: str) -> argparse.ArgumentParser:
    """The options that `ai image`, `ai speech`, `ai music` and `ai video` share."""
    parser = argparse.ArgumentParser(
        prog=f"ai {command}",
        usage=f'ai {command} "<what>" [options] (see `ai help {command}`)',
        allow_abbrev=False,
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--set", action="append", default=[], metavar="<name>=<value>")
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--seed", type=int)
    parser.add_argument("--how", choices=sorted(NAMES))
    return parser


def _parse(
    parser: argparse.ArgumentParser, catalog: dict[str, Any], kind: str, arguments: list[str]
) -> argparse.Namespace:
    """Any option of a model that makes this can be written as --<name> <value>, as well as with --set."""
    names = {
        name
        for model, entry in catalog["models"].items()
        if makes(catalog, model) == kind
        for name in entry.get("options", {})
    }
    for name in sorted(names):
        with suppress(argparse.ArgumentError):  # it's one that the command has anyway, such as --size
            parser.add_argument(f"--{name}", dest=f"option {name}")
    args = parser.parse_args(arguments)
    given = {name: vars(args).get(f"option {name}") for name in names}
    args.set += [f"{name}={value}" for name, value in given.items() if value is not None]
    return args


def _maker(
    catalog: dict[str, Any],
    action: Action,
    model: str,
    backend: str | None,
    changes: list[str],
) -> Connection:
    """The model, running, with its settings for this action."""
    connection = resolve(catalog, model, backend)
    if makes(catalog, model) != action.kind:
        raise ValueError(f"{model} doesn't make {action.kind}")
    entry = catalog["models"][model]
    asked = read(entry, changes)
    if unknown := asked.keys() - options(entry, action.name).keys():
        print(
            f"{short_name(catalog, model)} doesn't list {', '.join(sorted(unknown))} for this, so it may "
            f"take no notice (ai help {short_name(catalog, model)})",
            file=sys.stderr,
        )
    connection = replace(connection, settings=usual(entry, action.name) | asked)
    _start_if_needed(catalog, connection)
    return connection


def _show(made: Iterable[Path], folder: Path, about: Callable[[Path], str] = lambda _: "") -> list[Path]:
    """Only the files go to stdout, so that scripts can use them."""
    began, files = time.time(), []
    waiting = iter(made)
    while path := _next(waiting):
        files.append(path)
        print(path.resolve(), flush=True)
        print(f"  took {time.time() - began:.0f} s{about(path)}", file=sys.stderr)
        began = time.time()
    _in_windows(folder)
    return files


def _in_windows(folder: Path) -> None:
    if shutil.which("wslpath"):
        windows = subprocess.run(["wslpath", "-w", folder.resolve()], capture_output=True, text=True)
        print(f"In Windows: {windows.stdout.strip()}", file=sys.stderr)


def _train(catalog: dict[str, Any], arguments: list[str]) -> int:
    try:
        folder = training.train(catalog, arguments)
    except (ValueError, RuntimeError, OSError) as error:
        print(f"ai train: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    if not folder:
        return 1
    print(folder)
    _in_windows(folder)
    model, name = folder.parents[1].name, folder.name
    command = next(kind[2] for kind in menu.KINDS if kind[0] == makes(catalog, model))
    print(
        f"compare.jpg there shows each step. If an earlier one looks better, change `source` in lora.toml.\n"
        f'To use it: ai {command} "a red fox" --model {short_name(catalog, model)} --lora {name}',
        file=sys.stderr,
    )
    return 0


def _next(made: Iterator[Path]) -> Path | None:
    with working("Working on it"):
        return next(made, None)


def _session(
    catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str], output: Path
) -> None:
    """What the menu ends in (so it's not in the help): the same as the command, but it stays open."""
    parser = _file_parser("session")
    parser.add_argument("command", choices=MAKERS)
    parser.add_argument("--from", "--like", "--lyrics", type=Path, dest="start")
    args = parser.parse_args(arguments)
    kind = {"image": "images"}.get(args.command, args.command)
    model = model or next(name for name in catalog["models"] if makes(catalog, name) == kind)
    usual = next(a for a in ACTIONS if a.kind == kind and a.name in can(catalog, model))
    if usual.needs and not args.start:
        args.start = menu.begin_with(output, usual.needs)
        if not args.start:
            return
    model, backend, action = choose(catalog, kind, model, backend, args.start, args.how)
    connection = _maker(catalog, action, model, backend, [])

    def make(given: list[str]) -> list[Path]:
        return MAKERS[args.command](catalog, model, connection.backend, given, output)

    begin = {"how": action.name, "start": args.start}
    Session(catalog, kind, model, connection.backend, output, make, **begin).run()


MAKERS = {"image": _image, "speech": _speech, "music": _music, "video": _video}


def _drill(catalog: dict[str, Any], model: str | None, backend: str | None, arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="ai drill", usage="ai drill [options] (see `ai help drill`)")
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
    paid = [c for c in ready if c.price]
    if paid and not model:
        names = ", ".join(f"{short_name(catalog, c.model)} on {c.backend}" for c in paid)
        if not sys.stdin.isatty() or not sys.stderr.isatty():
            sys.exit(f"ai: that would use {names}, which cost money. Say which one: --model <name>")
        runs = len(tasks) * args.times
        if not ask(f"This uses models that cost money: {names}.\n{runs} runs each, usually cents. Go ahead?"):
            return 1
    failed = 0
    for results in drill(args.agent, tasks * args.times, ready, args.timeout):
        passed = sum(not r.problem for r in results)
        failed += len(results) - passed
        first = results[0]
        seconds = sum(r.seconds for r in results)
        spent = sum(r.cost for r in results)
        cost = f"  about ${spent:.4f}" if spent else ""
        print(
            f"{first.model:18} {first.backend:10} {passed}/{len(results)} passed  {seconds:5.0f}s{cost}",
            flush=True,
        )
        for r in results:
            if r.problem:
                print(f"    {r.task}: {r.problem}", flush=True)
    for reason in skipped:
        print(f"skipped  {reason}")
    return 1 if failed or not ready else 0


if __name__ == "__main__":
    main()
