"""`ai train`: teach a model something new, such as a way of drawing, from a folder of examples. The result
is a LoRA, which `--lora <name>` uses (lora.py).

A model that can be taught has [train] in its model.toml, which says how. The server that does it,
servers/train, is the same for all of them, and runs like any other (servers/custom.py). Here that's a model
of its own, called <model>-train.

Training goes on if this computer loses touch, and the same command comes back to it. What it makes is
fetched as it appears, because the machine is deleted at the end."""

import argparse
import base64
import hashlib
import io
import json
import math
import re
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

from connect.catalog import Connection, full_name, output_folder, short_name
from connect.control import bring_up, dollars, stop, which
from connect.files import ask
from connect.lora import TRAINER, UNFINISHED
from connect.progress import Working, working
from connect.serving import SERVERS
from connect.where import PLACES, resolve

ENDINGS = {"pictures": (".png", ".jpg", ".jpeg", ".webp"), "videos": (".mp4", ".mov", ".webm")}
BIGGEST = 30e6  # bytes in a video, because the connection is slow
TEST = re.compile(r"step-(\d+)-(\d+)\.(jpg|webp)")  # what it makes at each step, to compare
CAN_SET = ("steps", "save_every")
START = 12  # minutes until it begins, usually
LOOK = 5  # seconds between looks at it
LOST = 5 * 60  # seconds without an answer
STUCK = 15 * 60  # seconds in which nothing has happened


class LostTouch(RuntimeError):
    """It may still be training, so the machine has to stay."""


def with_trainers(catalog: dict[str, Any]) -> dict[str, Any]:
    """The catalog, and the server that trains each model that can be taught, as if it were a model."""
    trainers = {}
    for name, entry in catalog["models"].items():
        if how := entry.get("train"):
            run = {"source": entry["run"]["source"]}
            run |= {key: how[key] for key in ("source", "gpu_memory", "memory") if key in how}
            trainers[f"{name}{TRAINER}"] = {
                "folder": SERVERS / "train",
                "alias": f"{short_name(catalog, name)}{TRAINER}",
                "makes": "loras",
                "run": run,
            }
    return catalog | {"models": catalog["models"] | trainers}


def train(catalog: dict[str, Any], arguments: list[str]) -> Path | None:
    """The folder with the LoRA, or nothing if the user said no."""
    args = _parse(arguments)
    model = full_name(catalog, args.model)
    entry = catalog["models"].get(model, {})
    if "train" not in entry:
        able = [short_name(catalog, name) for name, other in catalog["models"].items() if "train" in other]
        raise ValueError(f"{args.model} can't be trained (these can: {', '.join(able) or 'none here'})")
    if not re.fullmatch(r"\w[\w-]*", args.name):
        raise ValueError(f"{args.name!r} can't be a name: use letters, numbers and -")
    if args.name in entry.get("loras", {}):
        raise ValueError(f"{args.model} already has a LoRA called {args.name}: choose another name")
    how = entry["train"] | _changes(args.set)
    if not 1 <= how["save_every"] <= how["steps"]:
        raise ValueError(f"save_every has to be from 1 to {how['steps']}, the number of steps")
    request = {
        "begin": args.begin or f"{args.name}.",
        "steps": how["steps"],
        "save_every": how["save_every"],
        "try": getattr(args, "try") or how["try"],
        "toolkit": how.get("toolkit", {}),
        "examples": _examples(args.folder, how["examples"]),
    }
    checksum = hashlib.sha256(json.dumps(request).encode()).hexdigest()
    request["id"] = f"{args.name}-{checksum[:8]}"

    minutes = START + how["steps"] * how["seconds"] / 60
    hours = max(1, math.ceil(2 * minutes / 60))
    if hours > 12:
        raise ValueError(f"{how['steps']} steps would take about {minutes / 60:.0f} hours, which is too long")
    everything = with_trainers(catalog)
    trainer = f"{model}{TRAINER}"
    everything["models"][trainer]["run"]["hours"] = minutes / 60  # so that --rent can't be too little
    trainer, place = which(everything, trainer, args.on)
    count, kind = len(request["examples"]), " or ".join(how["examples"])
    print(
        f"Training {short_name(catalog, model)} on {count} {kind}, for {how['steps']} steps. "
        f"That's about {minutes:.0f} minutes in all.",
        file=sys.stderr,
    )
    if not bring_up(everything, trainer, place, hours, args.rent):
        return None
    folder = output_folder(catalog) / model / "loras" / args.name
    again = [model, args.name, str(args.folder.resolve()), "--begin", request["begin"], "--on", place]
    again += [part for what in request["try"] for part in ("--try", what)]
    again += [part for name in CAN_SET for part in ("--set", f"{name}={request[name]}")]
    try:
        _follow(resolve(everything, trainer, place), request, folder, again)
    except KeyboardInterrupt, LostTouch:
        print(
            "It may still be training. To come back to it, run the same command again. Once it's done, its\n"
            "machine is deleted after 30 minutes, and what wasn't fetched is lost. To stop it now: ai stop",
            file=sys.stderr,
        )
        raise
    except RuntimeError:
        stop(everything, place)
        raise
    _finish(folder, request, count, kind)
    if stop(everything, place):
        print("The LoRA is here, but its machine may still be running: ai stop", file=sys.stderr)
    return folder


def _follow(connection: Connection, request: dict[str, Any], folder: Path, again: list[str]) -> None:
    """Send the examples if it doesn't have them, then fetch what it makes until it's done. `again` is how
    to ask for the same thing, for the menu."""
    folder.mkdir(parents=True, exist_ok=True)
    mark = folder / UNFINISHED
    if not mark.is_file() or json.loads(mark.read_text())["id"] != request["id"]:
        for old in folder.glob("step-*"):  # from a try that failed. New ones would be the same size
            old.unlink()
        mark.write_text(json.dumps({"id": request["id"], "arguments": again}))
    sending, sent, seen = None, 0, None
    answered = moved = time.monotonic()
    with working("Training") as line:
        while True:
            try:
                last = json.loads(ask(connection, "/made/", timeout=30))
                answered = time.monotonic()
                if last.get("id") == request["id"]:
                    line.what = f"Training: step {last['step']} of {request['steps']}"
                    new = _fetch(connection, folder, last["files"], len(request["try"]), line)
                    if last["state"] == "failed":
                        raise _Failed(last["why"])
                    if last["state"] == "done":
                        return
                    if new or seen != last["step"]:
                        seen, moved = last["step"], time.monotonic()
                elif last.get("id") and last["state"] != "failed":
                    other = last["id"].rpartition("-")[0]
                    raise LostTouch(f"it's training {other}, or this with other options. Finish that first")
                elif not sending or not sending.is_alive():
                    if sent == 3:
                        raise _Failed("it doesn't take the examples")
                    sending, sent = _send(connection, request), sent + 1
            except _Failed as error:
                raise RuntimeError(str(error)) from None
            except LostTouch:
                raise
            except RuntimeError as error:
                if time.monotonic() - answered > LOST:
                    raise LostTouch(f"lost touch with it: {error}") from None
            if time.monotonic() - moved > STUCK:
                raise RuntimeError(f"nothing has happened for {STUCK // 60} minutes, so it's stuck")
            time.sleep(LOOK)


class _Failed(Exception):
    """The training itself went wrong."""


def _send(connection: Connection, request: dict[str, Any]) -> threading.Thread:
    """It answers only at the end, and by then the connection may have broken, so nothing waits for that."""

    def send() -> None:
        with suppress(RuntimeError):
            ask(connection, "/train", request, timeout=12 * 3600)

    thread = threading.Thread(target=send, daemon=True)
    thread.start()
    return thread


def _fetch(connection: Connection, folder: Path, files: dict[str, int], each: int, line: Working) -> bool:
    """Get those that aren't here yet, the small ones first. Was there anything new? Each step makes
    `each` tests, which arrive one by one."""
    missing = []
    for name, size in sorted(files.items(), key=lambda file: file[1]):
        path = folder / Path(name).name
        if not path.is_file() or path.stat().st_size != size:
            missing.append((path, size))
    for path, size in missing:
        if size > 1e6:
            line.what = f"Fetching {path.name} ({size / 1e6:.0f} MB)"
        part = path.with_suffix(".part")
        part.write_bytes(ask(connection, f"/made/{path.name}"))
        part.rename(path)
    tests = [name for name in files if TEST.fullmatch(name)]
    if len(tests) % each == 0 and any(TEST.fullmatch(path.name) for path, _ in missing):  # all of that step's
        line.say(f"New tests: {_compare(folder)}")
    return bool(missing)


def _compare(folder: Path, size: int = 384) -> Path:
    """One picture of all the tests: a row for each step. A video's is from its middle."""
    found = {}
    for path in folder.iterdir():
        if name := TEST.fullmatch(path.name):
            found[int(name[1]), int(name[2])] = path
    steps = sorted({step for step, _ in found})
    sheet = Image.new("RGB", (size * max(number for _, number in found), size * len(steps)), "white")
    for (step, number), path in found.items():
        with Image.open(path) as picture:
            picture.seek(getattr(picture, "n_frames", 1) // 2)
            sheet.paste(
                ImageOps.pad(picture.convert("RGB"), (size, size)),
                ((number - 1) * size, steps.index(step) * size),
            )
    draw = ImageDraw.Draw(sheet)
    for row, step in enumerate(steps):
        style = {"font_size": 24, "fill": "white", "stroke_width": 3, "stroke_fill": "black"}
        draw.text((10, row * size + 8), f"step {step}" if step else "before", **style)
    path = folder / "compare.jpg"
    sheet.save(path, quality=90)
    return path


def _finish(folder: Path, request: dict[str, Any], count: int, kind: str) -> None:
    versions = sorted(folder.glob("step-*.safetensors"))
    if not versions:
        raise RuntimeError("it finished without making a LoRA")
    (folder / "lora.toml").write_text(
        f"# Trained on {count} {kind}, for {request['steps']} steps.\n"
        "# If an earlier step looks better in compare.jpg, put its file here.\n"
        f"source = {json.dumps(versions[-1].name)}\n"
        f"begin = {json.dumps(request['begin'], ensure_ascii=False)}\n"
    )
    (folder / UNFINISHED).unlink()


def _examples(folder: Path, kinds: list[str]) -> list[dict[str, str]]:
    """Each file, and what the text file beside it with the same name says is in it."""
    if not folder.is_dir():
        raise ValueError(f"there's no folder {folder}")
    found, silent = [], 0
    kind, endings = " or ".join(kinds), [ending for each in kinds for ending in ENDINGS[each]]
    for file in sorted(folder.iterdir()):
        if file.suffix.lower() in endings:
            text = file.with_suffix(".txt")
            says = text.read_text().strip() if text.is_file() else ""
            silent += not says
            is_picture = file.suffix.lower() in ENDINGS["pictures"]
            content = _smaller(file) if is_picture else _video(file)
            ending = ".jpg" if is_picture else file.suffix.lower()
            found.append({"kind": ending, "content": base64.b64encode(content).decode(), "says": says})
    if not found:
        raise ValueError(f"{folder} has no {kind} ({', '.join(endings)})")
    if silent:
        print(
            f"{silent} of the {len(found)} {kind} have no description. It learns better with a sentence\n"
            "about what's in each, in a text file with the same name: 03.txt for 03.jpg.",
            file=sys.stderr,
        )
    return found


def _smaller(file: Path) -> bytes:
    """No bigger than training uses, because the connection is slow."""
    content = io.BytesIO()
    try:
        with Image.open(file) as picture:
            whole = ImageOps.exif_transpose(picture).convert("RGB")
    except UnidentifiedImageError, OSError:
        raise ValueError(f"{file} isn't a picture that can be read") from None
    whole.thumbnail((1536, 1536))
    whole.save(content, "JPEG", quality=95)
    return content.getvalue()


def _video(file: Path) -> bytes:
    if file.stat().st_size > BIGGEST:
        raise ValueError(
            f"{file} is too big: cut it to a few seconds, or make it smaller ({BIGGEST / 1e6:.0f} MB)"
        )
    return file.read_bytes()


def _changes(asked: list[str]) -> dict[str, int]:
    changes = {}
    for change in asked:
        name, _, value = change.partition("=")
        if name not in CAN_SET or not value.isdecimal():
            raise ValueError(f"--set {change}: write <name>=<number>, for one of: {', '.join(CAN_SET)}")
        changes[name] = int(value)
    return changes


def _parse(arguments: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ai train",
        usage="ai train <model> <name> <folder> [options]",
        description="Teach a model something from a folder of examples, each with a text file that says "
        "what's in it. Then use it: --lora <name>",
    )
    parser.add_argument("model")
    parser.add_argument("name", help="what to call the result")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--begin", help='what switches it on, and `ai` adds it (default: "<name>.")')
    parser.add_argument(
        "--try", action="append", metavar="<what>", help="make this at each save, to compare. Repeat for more"
    )
    parser.add_argument(
        "--set", action="append", default=[], metavar="<name>=<n>", help=f"change {' or '.join(CAN_SET)}"
    )
    parser.add_argument("--on", help="where: " + ", ".join(PLACES))
    parser.add_argument("--rent", type=dollars, help="agree to pay for a machine, at most this many dollars")
    return parser.parse_args(arguments)
