"""`ai backup` and `ai backups`: our own copies of models and of the servers that run them, in case the
originals disappear. config.toml says where they can be, as `storage`. In each storage:

    <model>/                  the model's files, and SAVED.json, which says which version it is
    loras/<model>/<name>/     the same for a LoRA
    servers/<model>.tar.zst   its server: a Docker image. servers/<model>.json says which build it is

servers/save.py writes them, and servers/storage.sh finds them again when a model starts."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from connect import saver
from connect.catalog import full_name, output_folder
from connect.ec2 import account, aws, find_saver
from connect.rented import RentError
from connect.serving import SERVERS, serving

OWN = "sha256:"  # how the version of a LoRA of our own begins, which has no commit
EXAMPLES = """\
examples:
  ai backup qwen4-35b --to s3                    the model and its server
  ai backup qwen4-35b --to drive --only server   just one of them
  ai backup deepseek-v4.1-flash --to s3 --frozen
  ai backup z-image/pixel-art --to s3            one of its LoRAs
  ai backup z-image/ink --from s3                bring back one that you trained

config.toml lists the storages, and how to add one. For one at Amazon, this rents a small machine that
does the copying (about $0.25 an hour) and deletes itself. For any other, this computer does it.
"""


class Job(NamedTuple):
    """One thing to save."""

    model: str
    source: str = ""  # of the model, or nothing if this is its server
    serving: str = ""  # how to build its server, from serving.py
    build: str = ""  # and which build that is
    own: Path | None = None  # a LoRA that's only here: its file
    begin: str = ""  # and what a prompt for it starts with

    @property
    def image(self) -> str:
        return f"self-hosted-ai:{self.model}"  # as in gpu.sh and container.sh

    def command(self, storage: Storage) -> list[str]:
        """What to run servers/save.py with."""
        if self.source:
            return ["model", self.source, f"{storage.at}/{self.model}"]
        return ["server", self.image, self.build, f"{storage.at}/servers/{self.model}"]


class Storage:
    def __init__(self, name: str, entry: dict[str, str]) -> None:
        self.name = name
        self.profile = entry.get("profile", "")
        self.at = entry["at"].rstrip("/")
        self.at_amazon = self.at.startswith("s3://")
        self.is_folder = "://" not in self.at
        if self.is_folder:
            self.at = str(Path(self.at).expanduser())
        elif self.at_amazon and "{account}" in self.at:
            self.at = self.at.replace("{account}", account())
        address = urlsplit(self.at)
        path = address.netloc + address.path if self.at_amazon else address.path
        self.bucket, _, self.prefix = path.strip("/").partition("/")
        self.prefix += "/" if self.prefix else ""

    def _aws(self, *arguments: str) -> str:
        if self.at_amazon:
            return aws(*arguments)
        address = urlsplit(self.at)
        elsewhere = ["--endpoint-url", f"{address.scheme}://{address.netloc}"]
        elsewhere += ["--profile", self.profile] if self.profile else []
        return aws(*arguments, *elsewhere, region=None)

    def files(self) -> dict[str, tuple[int, bool]]:
        """Each file, its size, and whether it's frozen."""
        if self.is_folder:
            root = Path(self.at)
            if not root.is_dir():
                raise RentError(f"{self.at} isn't there")
            return {
                str(f.relative_to(root)): (f.stat().st_size, False) for f in root.rglob("*") if f.is_file()
            }
        listed = self._aws(
            *("s3api", "list-objects-v2", "--bucket", self.bucket, "--prefix", self.prefix),
            *("--query", "Contents[].[Key, Size, StorageClass]", "--output", "json"),
        )
        return {
            key.removeprefix(self.prefix): (size, kind == "DEEP_ARCHIVE")
            for key, size, kind in json.loads(listed or "null") or []
        }

    def read(self, path: str) -> dict[str, Any]:
        """One of our own lists, or nothing if it isn't there."""
        try:
            if self.is_folder:
                return json.loads((Path(self.at) / path).read_text())
            return json.loads(self._aws("s3", "cp", self._address(path), "-"))
        except OSError, RentError, ValueError:
            return {}

    def copy(self, path: str, folder: str) -> None:
        """Copy a folder in it to this computer."""
        if self.is_folder:
            shutil.copytree(Path(self.at) / path, folder, dirs_exist_ok=True)
        else:
            self._aws("s3", "sync", "--only-show-errors", self._address(path), folder)

    def put(self, file: Path, path: str) -> None:
        """Copy a file from this computer into it."""
        if self.is_folder:
            whole = Path(self.at) / path
            whole.parent.mkdir(parents=True, exist_ok=True)
            part = whole.with_name(f"{whole.name}.unfinished")
            shutil.copyfile(file, part)
            part.replace(whole)
        else:
            self._aws("s3", "cp", "--only-show-errors", str(file), self._address(path))

    def _address(self, path: str) -> str:
        return f"s3://{self.bucket}/{self.prefix}{path}"


def is_published(source: str) -> bool:
    """Is it `<maker>/<name>@<commit>` at Hugging Face, and not a file on this computer?"""
    return bool(re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", source))


def get_saved(catalog: dict[str, Any], path: str, source: str, folder: str) -> bool:
    """Copy this version of something small here, from the first storage that has it."""
    for name, entry in catalog.get("storage", {}).items():
        try:
            storage = Storage(name, entry)
            if storage.read(f"{path}/SAVED.json").get("source") == source:
                storage.copy(path, folder)
                return True
        except OSError, RentError:  # not plugged in, signed out, or frozen
            continue
    return False


def _job(catalog: dict[str, Any], name: str, part: str) -> Job | None:
    """How to save a model or its server, or nothing if that isn't a thing of its own."""
    model, _, lora = name.removeprefix("loras/").partition("/")
    if lora:
        model = full_name(catalog, model)
        entry = catalog["models"].get(model, {}).get("loras", {}).get(lora)
        if not entry:
            raise ValueError(f"{model} has no LoRA {lora!r}")
        if part != "model":
            return None
        where, source = f"loras/{model}/{lora}", entry["source"]
        if is_published(source):
            return Job(where, source=source)
        file = entry["folder"] / Path(source).expanduser()
        if not file.is_file():
            raise ValueError(f"the LoRA {model}/{lora} should be at {file}, but it isn't there")
        return Job(where, source=_checksum(file), own=file, begin=entry.get("begin", ""))
    run = catalog["models"].get(name, {}).get("run", {})
    archive = catalog.get("archive", {})
    if "source" not in run and name not in archive:
        own = [n for n, model in catalog["models"].items() if "source" in model.get("run", {})]
        raise ValueError(
            f"nothing says where {name!r} comes from (it does for: {', '.join([*own, *archive])})"
        )
    if part == "model":
        # A small one that has a server of its own is inside it.
        whole = run.get("gpu_memory") == 0
        return None if whole else Job(name, source=run.get("source") or archive[name])
    if "source" not in run:
        return None
    how = serving(catalog, name)
    [build] = [line.removeprefix("build=") for line in how.splitlines() if line.startswith("build=")]
    return Job(name, serving=how, build=build)


def _checksum(file: Path) -> str:
    with file.open("rb") as content:
        return f"{OWN}{hashlib.file_digest(content, 'sha256').hexdigest()}"


def _save_own(storage: Storage, job: Job) -> None:
    """The version of a LoRA that's in use, and what's needed to use it. SAVED.json is last, as in save.py."""
    size = job.own.stat().st_size
    print(f"Copying {job.model} to {storage.name} ({size / 1e6:.0f} MB)...", flush=True)
    with tempfile.TemporaryDirectory() as folder:
        about, listing = Path(folder) / "lora.toml", Path(folder) / "SAVED.json"
        about.write_text(
            f"source = {json.dumps(job.own.name)}\nbegin = {json.dumps(job.begin, ensure_ascii=False)}\n"
        )
        listing.write_text(json.dumps({"source": job.source, "bytes": size}))
        storage.put(job.own, f"{job.model}/{job.own.name}")
        for file in (about, listing):
            storage.put(file, f"{job.model}/{file.name}")
    print(f"Saved {job.model}.")


def _get_own(catalog: dict[str, Any], storage: Storage, name: str) -> None:
    """Bring one back, to where `ai train` put it."""
    model, _, lora = name.partition("/")
    model = full_name(catalog, model)
    if not re.fullmatch(r"\w[\w-]*", lora):
        raise ValueError(f"only a LoRA of your own has to be brought back, as <model>/<name>, and not {name}")
    folder = output_folder(catalog) / model / "loras" / lora
    if folder.exists() or lora in catalog["models"].get(model, {}).get("loras", {}):
        raise ValueError(f"{name} is here already")
    source = storage.read(f"loras/{model}/{lora}/SAVED.json").get("source", "")
    if not source.startswith(OWN):
        raise ValueError(f"{storage.name} has no LoRA of your own called {name}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as whole:
        storage.copy(f"loras/{model}/{lora}", whole)
        (Path(whole) / "SAVED.json").unlink()
        file = Path(whole) / tomllib.loads((Path(whole) / "lora.toml").read_text())["source"]
        if _checksum(file) != source:
            raise RuntimeError(f"the copy of {name} in {storage.name} isn't what was saved")
        shutil.copytree(whole, folder)
    print(f"{name} is back, in {folder}")


def save(catalog: dict[str, Any], arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="ai backup", epilog=EXAMPLES, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    places = catalog.get("storage", {})
    parser.add_argument("models", nargs="+", metavar="model")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--to", choices=places, help="which storage to copy to")
    which.add_argument("--from", dest="back", choices=places, help="bring back a LoRA that you trained")
    parser.add_argument("--only", choices=["model", "server"], help="default: both")
    parser.add_argument("--frozen", action="store_true", help="at Amazon: far cheaper, but slow to get back")
    args = parser.parse_args(arguments)
    try:
        chosen = args.to or args.back
        storage = Storage(chosen, places[chosen])
        if args.back:
            for name in args.models:
                _get_own(catalog, storage, name)
            return 0
        if args.frozen and not storage.at_amazon:
            raise ValueError(f"only a storage at Amazon can freeze copies, and {storage.name} isn't")
        jobs = []
        for name in dict.fromkeys(full_name(catalog, model) for model in args.models):
            found = [_job(catalog, name, part) for part in [args.only] if part] or [
                _job(catalog, name, part) for part in ("model", "server")
            ]
            if not any(found):
                raise ValueError(f"{name} has no {args.only} of its own to save")
            jobs += [job for job in found if job and _is_needed(storage, job)]
        for job in jobs:
            if job.own:  # it's small, and only here
                _save_own(storage, job)
        jobs = [job for job in jobs if not job.own]
        if not jobs:
            return 0
        if storage.at_amazon:
            saver.rent([(job, job.command(storage)) for job in jobs], storage, args.frozen)
            return 0
        return _save_here(storage, jobs)
    except (ValueError, RuntimeError) as error:
        print(f"ai backup: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _is_needed(storage: Storage, job: Job) -> bool:
    """False if it's saved already. A saved server can be made again, so another build is replaced, but a
    model may be the last copy, so another version of one is an error."""
    if job.source:
        version = storage.read(f"{job.model}/SAVED.json").get("source")
        if version and version != job.source:
            raise ValueError(
                f"{storage.name} has another version of {job.model} ({version}). To replace it, first delete"
                f" {storage.at}/{job.model}"
            )
        done = bool(version)
    else:
        done = storage.read(f"servers/{job.model}.json").get("build") == job.build
    if done:
        print(f"{storage.name} already has {job.model}'s {'model' if job.source else 'server'}.")
    return not done


def _save_here(storage: Storage, jobs: list[Job]) -> int:
    for job in jobs:
        if job.serving:
            print(f"Getting {job.model}'s server...", flush=True)
            get = '. "$1/storage.sh"; eval "$2"; get_server "$3" "$4"'
            arguments = [str(SERVERS), job.serving, job.model, job.image]
            if subprocess.run(["bash", "-euo", "pipefail", "-c", get, "bash", *arguments]).returncode:
                raise RuntimeError(f"couldn't get {job.model}'s server (is Docker running?)")
        command = [sys.executable, str(SERVERS / "save.py"), *job.command(storage)]
        command += ["--profile", storage.profile] if storage.profile else []
        if subprocess.run(command, env=os.environ).returncode:
            raise RuntimeError("that didn't finish. Run it again to carry on")
    return 0


def saved(catalog: dict[str, Any]) -> int:
    """List what each storage has."""
    problems, kept = [], set()
    for name, entry in catalog.get("storage", {}).items():
        try:
            storage = Storage(name, entry)
            files = storage.files()
        except RentError as error:
            problems.append(f"can't look in {name}: {error}")
            continue
        print(f"{name} ({storage.at})")
        lists = [path for path in files if path.endswith("/SAVED.json") or _is_server(path)]
        with ThreadPoolExecutor(8) as pool:
            contents = dict(zip(lists, pool.map(storage.read, lists), strict=True))
        for path, content in sorted(contents.items()):
            is_server = _is_server(path)
            model = path.removeprefix("servers/").removesuffix(".json").removesuffix("/SAVED")
            what = "server" if is_server else "model"
            inside = f"servers/{model}.tar.zst" if is_server else f"{model}/"
            frozen = any(cold for file, (_, cold) in files.items() if file.startswith(inside))
            notes = [f"{content.get('bytes', 0) / 1e9:.1f} GB"] + ["frozen"] * frozen
            try:
                job = _job(catalog, model, what)
            except ValueError:
                is_own = str(content.get("source", "")).startswith(OWN)
                back = f"not here. To bring it back: ai backup {model.removeprefix('loras/')} --from {name}"
                notes.append(back if is_own else "no model here uses it")
            else:
                key = "build" if is_server else "source"
                if job and content.get(key) == getattr(job, key):
                    kept.add((model, what))
                else:
                    notes.append("another version, so it isn't used")
            print(f"  {model:24} {what:7} {', '.join(notes)}")
        if not contents:
            print("  nothing yet")
    missing = [
        f"{model} ({' and '.join(parts)})"
        for model, entry in catalog["models"].items()
        if "source" in entry.get("run", {})
        if (parts := [p for p in ("model", "server") if _job(catalog, model, p) and (model, p) not in kept])
    ]
    for model, entry in catalog["models"].items():
        for name in entry.get("loras", {}):
            if (f"loras/{model}/{name}", "model") not in kept:
                missing.append(f"{model}/{name} (LoRA)")
    if missing:
        print(f"Not saved: {', '.join(missing)}")
    if any(entry["at"].startswith("s3://") for entry in catalog.get("storage", {}).values()):
        try:
            if machine := find_saver():
                print(f"{machine} is saving more now. It deletes itself when it's done.")
        except RentError:
            pass  # said above
    for problem in problems:
        print(f"ai backups: {problem}", file=sys.stderr)
    return bool(problems)


def _is_server(path: str) -> bool:
    return path.startswith("servers/") and path.endswith(".json")
