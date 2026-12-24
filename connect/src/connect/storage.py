"""`ai backup` and `ai backups`: our own copies of models and of the servers that run them, in case the
originals disappear. config.toml says where they can be, as `storage`. In each storage:

    <model>/                  the model's files, and SAVED.json, which says which version it is
    loras/<model>/<name>/     the same for a LoRA
    servers/<model>.json      its server, a Docker image: which build it is, and the files that it's made of
    servers/layers/           most of those files. Servers share them, so each is saved once

servers/save.py writes them, and servers/storage.sh finds them again when a model starts. `[backup]` in
config.toml says which storage each goes to.

A storage can also be where a LoRA comes from: its `source` is then <storage>:<path>."""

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
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import urlsplit

from connect import saver
from connect.catalog import full_name, makes, output_folder
from connect.ec2 import account, aws, find_saver
from connect.place import ask
from connect.rented import RentError
from connect.serving import SERVERS, serving

OWN = "sha256:"  # how the version of a LoRA of our own begins, which has no commit
CACHE = Path.home() / ".cache/self-hosted-ai/loras"
PRICE = 0.023  # dollars a month for each GB at Amazon, unless it's frozen (us-east-2, December 2026)
PARTS = ("model", "server")
SERVER, SMALL_SERVER, SHARED = 12e9, 1e9, 0.1e9  # about how big one is, and what another like it adds
EXAMPLES = """\
examples:
  ai backup qwen4-35b                            the model and its server, to where [backup] says
  ai backup --all                                everything that isn't there yet. It says what it costs first
  ai backup --check                              what would still work if you had nothing but the copies
  ai backup qwen4-35b --to drive --only server   just one of them
  ai backup deepseek-v4.1-flash --to s3 --frozen
  ai backup z-image/pixel-art --to s3            one of its LoRAs
  ai backup z-image/ink --from s3                bring back one that you trained

config.toml lists the storages, how to add one, and what goes in each ([backup]). For one at Amazon, this
rents a small machine that does the copying (about $0.25 an hour) and deletes itself. For any other, this
computer does it.
"""


class Job(NamedTuple):
    """One thing to save."""

    model: str
    source: str = ""  # of the model, or nothing if this is its server
    serving: str = ""  # how to build its server, from serving.py
    build: str = ""  # and which build that is
    own: dict[str, Any] | None = None  # a LoRA that isn't published: what its lora.toml says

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

    def stamp(self, path: str) -> str:
        """Something that changes when a file in a bucket does."""
        head = ("s3api", "head-object", "--bucket", self.bucket, "--key", f"{self.prefix}{path}")
        return re.sub(r"\W", "", self._aws(*head, "--query", "ETag", "--output", "text"))

    def get(self, path: str, file: Path) -> None:
        """Copy one file in a bucket to this computer. Only a whole one gets its name."""
        file.parent.mkdir(parents=True, exist_ok=True)
        part = file.with_name(f"{file.name}.unfinished")
        self._aws("s3", "cp", "--only-show-errors", self._address(path), str(part))
        part.replace(file)


def locate(catalog: dict[str, Any], name: str, entry: dict[str, Any]) -> Path:
    """The file of a LoRA that isn't published: beside its lora.toml, elsewhere here, or in a storage.
    One in a bucket is copied here once, until it changes. With a `sha256`, it can't be any other file."""
    source, wanted = entry["source"], entry.get("sha256", "")
    place, colon, path = source.partition(":")
    storage = None
    if colon:
        if place not in catalog.get("storage", {}):
            have = ", ".join(["huggingface", *catalog.get("storage", {})])
            raise ValueError(f"the LoRA {name} is in {place!r}, which isn't a storage here (there's: {have})")
        storage = Storage(place, catalog["storage"][place])
    if storage and not storage.is_folder:
        file = CACHE / name / (wanted[:16] or storage.stamp(path)) / Path(path).name
        if not file.is_file():
            storage.get(path, file)
    else:
        file = Path(storage.at) / path if storage else entry["folder"] / Path(source).expanduser()
    if not file.is_file():
        raise ValueError(f"the LoRA {name} should be at {file}, but it isn't there")
    if wanted and _checksum(file) != f"{OWN}{wanted}":
        raise ValueError(f"the LoRA {name} isn't the file that its sha256 is for: {file}")
    return file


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
        known = entry.get("sha256")
        version = f"{OWN}{known}" if known else _checksum(locate(catalog, f"{model}/{lora}", entry))
        return Job(where, source=version, own=entry)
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


def _save_own(catalog: dict[str, Any], storage: Storage, job: Job) -> None:
    """The version of a LoRA that's in use, and what's needed to use it. SAVED.json is last, as in save.py."""
    file = locate(catalog, job.model.removeprefix("loras/"), job.own)
    size = file.stat().st_size
    print(f"Copying {job.model} to {storage.name} ({size / 1e6:.0f} MB)...", flush=True)
    with tempfile.TemporaryDirectory() as folder:
        about, listing = Path(folder) / "lora.toml", Path(folder) / "SAVED.json"
        begin = json.dumps(job.own.get("begin", ""), ensure_ascii=False)
        about.write_text(f"source = {json.dumps(file.name)}\nbegin = {begin}\n")
        listing.write_text(json.dumps({"source": job.source, "bytes": size}))
        for each in (file, about, listing):
            storage.put(each, f"{job.model}/{each.name}")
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
    parser.add_argument("models", nargs="*", metavar="model")
    parser.add_argument("--all", action="store_true", help="every model here, and every LoRA")
    parser.add_argument("--check", action="store_true", help="what would still work with only the copies")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--to", choices=places, help="which storage to copy to (default: what [backup] says)")
    which.add_argument("--from", dest="back", choices=places, help="bring back a LoRA that you trained")
    parser.add_argument("--only", choices=["model", "server"], help="default: both")
    parser.add_argument("--frozen", action="store_true", help="at Amazon: far cheaper, but slow to get back")
    args = parser.parse_args(arguments)
    if args.check:
        return saved(catalog, alone=True)
    if bool(args.models) == args.all or (args.all and args.back):
        parser.error("which model? Or --all")
    try:
        if args.back:
            for name in args.models:
                _get_own(catalog, Storage(args.back, places[args.back]), name)
            return 0
        names = everything(catalog) if args.all else [_whole_name(catalog, model) for model in args.models]
        jobs = _jobs(catalog, dict.fromkeys(names), args)
        if args.frozen and (other := [storage.name for storage, _ in jobs if not storage.at_amazon]):
            raise ValueError(f"only a storage at Amazon can freeze copies, and {other[0]} isn't")
        needed = [
            (storage, [job for job in found if _is_needed(storage, job, args.all)]) for storage, found in jobs
        ]
        needed = [(storage, found) for storage, found in needed if found]
        if args.all and not needed:
            print("Everything is saved where [backup] says.")
        # Naming one in a script is agreeing to it. A person is asked, if it costs something.
        rents = any(storage.at_amazon and not job.own for storage, found in needed for job in found)
        if (
            needed
            and (args.all or (rents and sys.stdin.isatty()))
            and not _agreed(catalog, needed, args.frozen)
        ):
            return 1
        return max([_save_in(catalog, storage, found, args) for storage, found in needed], default=0)
    except (ValueError, RuntimeError) as error:
        print(f"ai backup: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def everything(catalog: dict[str, Any]) -> list[str]:
    """What there is to save: each model that we run, and each LoRA."""
    models = [name for name, entry in catalog["models"].items() if "source" in entry.get("run", {})]
    return models + [
        f"{n}/{lora}" for n, entry in catalog["models"].items() for lora in entry.get("loras", {})
    ]


def goes_to(catalog: dict[str, Any], name: str, part: str) -> list[str]:
    """The storages that [backup] gives a model, its server or a LoRA. Its own line beats its kind's."""
    known = {"models", "servers", "loras", *everything(catalog), *catalog.get("archive", {})}
    wanted = {_whole_name(catalog, key): value for key, value in catalog.get("backup", {}).items()}
    if unknown := wanted.keys() - known:
        raise ValueError(f"[backup] has {', '.join(sorted(unknown))}, which isn't a model or a LoRA here")
    kind = "loras" if "/" in name else f"{part}s"
    found = wanted.get(name, wanted.get(kind, []))
    found = [found] if isinstance(found, str) else found
    if unknown := set(found) - catalog.get("storage", {}).keys():
        raise ValueError(f"[backup] has {', '.join(sorted(unknown))}, which isn't a storage in config.toml")
    model, _, lora = name.partition("/")
    source = catalog["models"][model]["loras"][lora]["source"] if lora else ""
    return [storage for storage in found if not source.startswith(f"{storage}:")]  # it's there already


def _jobs(
    catalog: dict[str, Any], names: Iterable[str], args: argparse.Namespace
) -> list[tuple[Storage, list[Job]]]:
    """What to save in each storage. What can't be saved is an error, but doesn't stop the rest of --all."""
    found: dict[str, list[Job]] = {}
    for name in names:
        try:
            jobs = {part: _job(catalog, name, part) for part in ([args.only] if args.only else PARTS)}
        except ValueError as error:
            if not args.all:
                raise
            print(f"Skipped: {error}", file=sys.stderr)
            continue
        if not args.all and not any(jobs.values()):
            raise ValueError(f"{name} has no {args.only} of its own to save")
        for part, job in jobs.items():
            if not job:
                continue
            where = [args.to] if args.to else goes_to(catalog, name, part)
            if not where and not args.all:
                raise ValueError(f"nothing under [backup] says where to save {name}. Add --to <storage>")
            for place in where:
                found.setdefault(place, []).append(job)
    storages = [(Storage(place, catalog["storage"][place]), jobs) for place, jobs in found.items()]
    for storage, _ in storages:
        if storage.is_folder and not Path(storage.at).is_dir():  # or it would fill the disk under a drive
            raise ValueError(f"{storage.name} isn't there: plug it in, or make the folder {storage.at}")
    return storages


def _whole_name(catalog: dict[str, Any], name: str) -> str:
    """<model> or <model>/<LoRA>, with the model's full name."""
    model, slash, lora = name.removeprefix("loras/").partition("/")
    return f"{full_name(catalog, model)}{slash}{lora}"


def _agreed(catalog: dict[str, Any], needed: list[tuple[Storage, list[Job]]], frozen: bool) -> bool:
    """Say how much there is, and what it costs. Only a person can say yes."""
    for storage, jobs in needed:
        bases: set[str] = set()
        sizes = [_size(catalog, job, bases) for job in jobs]
        for job, size in zip(jobs, sizes, strict=True):
            what = "LoRA" if job.model.startswith("loras/") else "model" if job.source else "server"
            about = "about " if job.serving else ""
            print(f"  {job.model:32} {what:7} {f'{about}{size / 1e9:.1f} GB' if size else 'unknown size'}")
        total = sum(sizes) / 1e9
        cost = f", about ${total * PRICE:.2f} a month" if storage.at_amazon and not frozen else ""
        print(f"To {storage.name}: {total:.0f} GB{cost}{', and some of unknown size' if 0 in sizes else ''}")
        if storage.at_amazon and any(not job.own for job in jobs):
            print("A small rented machine does the copying, for about $0.25 an hour.")
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("only a person can agree to that: in a script, name each model")
    return ask("Go ahead?")


def _size(catalog: dict[str, Any], job: Job, bases: set[str]) -> float:
    """In bytes, or 0 if that can't be found out. `bases` is what the servers before it were built on."""
    if job.own:
        return locate(catalog, job.model.removeprefix("loras/"), job.own).stat().st_size
    if job.serving:
        entry = catalog["models"][job.model]
        base = re.findall(r"(?m)^FROM (\S+)", (entry["folder"] / "Dockerfile").read_text())[-1]
        if base in bases:
            return SHARED
        bases.add(base)
        return SERVER if entry["run"]["gpu_memory"] else SMALL_SERVER
    code = "import sys; sys.path.insert(0, sys.argv[1]); from save import model_files; "
    code += "print(sum(file.size for file in model_files(sys.argv[2])))"
    command = [sys.executable, "-c", code, str(SERVERS), job.source]
    done = subprocess.run(command, capture_output=True, text=True)
    return 0 if done.returncode else float(done.stdout.split()[-1])


def _save_in(catalog: dict[str, Any], storage: Storage, jobs: list[Job], args: argparse.Namespace) -> int:
    for job in jobs:
        if job.own:  # it's small, and may be only here
            _save_own(catalog, storage, job)
    jobs = [job for job in jobs if not job.own]
    if not jobs:
        return 0
    if not storage.at_amazon:
        return _save_here(storage, jobs)
    later = []
    while True:
        try:
            saver.rent([(job, job.command(storage)) for job in jobs], storage, args.frozen)
            break
        except saver.TooMany:
            if not args.all or len(jobs) == 1:
                raise
            later.append(jobs.pop())
    if later:
        print(
            f"That's as many as one machine takes. For the other {len(later)}, run this again when it's done."
        )
    return 0


def _is_needed(storage: Storage, job: Job, is_part: bool) -> bool:
    """False if it's saved already. A saved server can be made again, so another build is replaced, but a
    model may be the last copy, so another version of one is an error, or skipped if this is part of --all."""
    if job.source:
        version = storage.read(f"{job.model}/SAVED.json").get("source")
        if version and version != job.source:
            problem = f"{storage.name} has another version of {job.model} ({version}). To replace it, first"
            problem += f" delete {storage.at}/{job.model}"
            if not is_part:
                raise ValueError(problem)
            print(f"Skipped: {problem}", file=sys.stderr)
            return False
        done = bool(version)
    else:
        listing = storage.read(f"servers/{job.model}.json")
        done = listing.get("build") == job.build and _parts(listing) <= storage.files().keys()
    if done and not is_part:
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


def saved(catalog: dict[str, Any], alone: bool = False) -> int:
    """List what each storage has, or what could still be done with those `alone`."""
    problems, kept, looked = [], set(), set()
    say = (lambda *_: None) if alone else print
    for name, entry in catalog.get("storage", {}).items():
        try:
            storage = Storage(name, entry)
            files = storage.files()
        except RentError as error:
            problems.append(f"can't look in {name}: {error}")
            continue
        say(f"{name} ({storage.at})")
        looked.add(name)
        lists = [path for path in files if path.endswith("/SAVED.json") or _is_server(path)]
        with ThreadPoolExecutor(8) as pool:
            contents = dict(zip(lists, pool.map(storage.read, lists), strict=True))
        used: set[str] = set()
        for path, content in sorted(contents.items()):
            is_server = _is_server(path)
            model = path.removeprefix("servers/").removesuffix(".json").removesuffix("/SAVED")
            what = "server" if is_server else "model"
            inside = tuple(_parts(content)) if is_server else f"{model}/"
            used |= _parts(content)
            frozen = any(cold for file, (_, cold) in files.items() if file.startswith(inside))
            notes = [f"{content.get('bytes', 0) / 1e9:.1f} GB"] + ["frozen"] * frozen
            try:
                job = _job(catalog, model, what)
            except ValueError:
                is_own = str(content.get("source", "")).startswith(OWN)
                back = f"not here. To bring it back: ai backup {model.removeprefix('loras/')} --from {name}"
                notes.append(back if is_own else "no model here uses it")
            except RentError as error:
                notes.append(f"can't compare it: {error}")
            else:
                key = "build" if is_server else "source"
                if not _parts(content) <= files.keys():
                    notes.append("part of it is missing, so it isn't used")
                elif job and content.get(key) == getattr(job, key):
                    kept.add((name, model, what))
                else:
                    notes.append("another version, so it isn't used")
            say(f"  {model:24} {what:7} {', '.join(notes)}")
        if not contents:
            say("  nothing yet")
        if used:
            total = sum(files[file][0] for file in used if file in files)
            say(f"  The servers share layers, so together they take {total / 1e9:.1f} GB.")
        if unused := [size for file, (size, _) in files.items() if _is_layer(file) and file not in used]:
            say(f"  No server uses {len(unused)} files in servers/layers/ ({sum(unused) / 1e9:.1f} GB).")
    if alone:
        for storage in sorted(looked):
            _still_works(catalog, storage, {(model, what) for place, model, what in kept if place == storage})
        for problem in problems:
            print(f"ai backup: {problem}", file=sys.stderr)
        return bool(problems)
    try:
        for storage, missing in _missing(catalog, kept).items():
            if storage in looked:
                print(f"Not in {storage}: {', '.join(missing)}")
    except ValueError as error:
        problems.append(str(error))
    if any(entry["at"].startswith("s3://") for entry in catalog.get("storage", {}).values()):
        try:
            if machine := find_saver():
                print(f"{machine} is saving more now. It deletes itself when it's done.")
        except RentError:
            pass  # said above
    for problem in problems:
        print(f"ai backups: {problem}", file=sys.stderr)
    return bool(problems)


def _still_works(catalog: dict[str, Any], storage: str, kept: set[tuple[str, str]]) -> None:
    """What this storage is enough for, if nothing could be downloaded any more."""
    on_amazon = catalog["storage"][storage]["at"].startswith("s3://")
    print(f"With only {storage}, {'a rented AWS machine' if on_amazon else 'this computer'} could run:")
    found, partly = [], []
    for name in everything(catalog):
        if "/" in name:
            continue
        parts = [part for part in PARTS if _job(catalog, name, part)]
        have = [part for part in parts if (name, part) in kept]
        if have == parts:
            loras = [
                lora
                for lora in catalog["models"][name].get("loras", {})
                if (f"loras/{name}/{lora}", "model") in kept
            ]
            needs = catalog["models"][name]["run"].get("gpu_memory")
            notes = [makes(catalog, name)] + [f"needs a {needs} GB GPU"] * bool(needs and not on_amazon)
            notes += [f"with {', '.join(loras)}"] * bool(loras)
            found.append(f"  {name:24} {', '.join(notes)}")
        elif have:
            partly.append(f"{name} (no {' or '.join(part for part in parts if part not in have)})")
    print("\n".join(found) or "  nothing yet: a model needs both its files and its server")
    if partly:
        print(f"  Not complete: {', '.join(partly)}")


def _missing(catalog: dict[str, Any], kept: set[tuple[str, str, str]]) -> dict[str, list[str]]:
    """What [backup] says should be in each storage, and isn't."""
    missing: dict[str, dict[str, list[str]]] = {}
    for name in everything(catalog):
        saved_as, kinds = (f"loras/{name}", ["model"]) if "/" in name else (name, PARTS)
        for part in kinds:
            if "/" not in name and not _job(catalog, name, part):
                continue
            for storage in goes_to(catalog, name, part):
                if (storage, saved_as, part) not in kept:
                    missing.setdefault(storage, {}).setdefault(name, []).append(
                        "LoRA" if "/" in name else part
                    )
    return {
        storage: [f"{name} ({' and '.join(parts)})" for name, parts in found.items()]
        for storage, found in missing.items()
    }


def _parts(listing: dict[str, Any]) -> set[str]:
    """The files that a saved server is made of."""
    return {f"servers/{part}" for part in listing.get("parts", [])}


def _is_layer(path: str) -> bool:
    return path.startswith("servers/layers/")


def _is_server(path: str) -> bool:
    return path.startswith("servers/") and path.endswith(".json")
