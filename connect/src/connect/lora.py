"""`--lora`: a small file that teaches a model something, such as a way of drawing. It works only with the
model it was made for. So each is in its model's folder: models/<model>/loras/<name>/lora.toml
says where it comes from. Those that `ai train` made are in the output folder instead, in the same way.

This computer gets the file, from a storage (storage.py) or Hugging Face, and has the model's server get it
too, or sends it over the connection (servers/incoming.py). So that's the same wherever the model runs."""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple

from connect.catalog import Connection, output_folder
from connect.progress import working
from connect.serving import SERVERS
from connect.storage import CACHE, get_saved, is_published, locate

TRAINER = "-train"  # how the name of the server that teaches a model ends
UNFINISHED = ".training"  # in a LoRA's folder until it's done: which training its files are from
NONE = "none"  # what to pick for no LoRA

BEFORE = re.compile(r"^(base_model\.model\.|diffusion_model\.|transformer\.)")  # each tool adds its own
HALVES = {
    ".lora_A.weight": ".lora_A.weight", ".lora_B.weight": ".lora_B.weight",
    ".lora_down.weight": ".lora_A.weight", ".lora_up.weight": ".lora_B.weight",
    ".lora.down.weight": ".lora_A.weight", ".lora.up.weight": ".lora_B.weight",
}  # fmt: skip


class Lora(NamedTuple):
    name: str
    file: Path
    strength: float
    begin: str  # what a prompt for it has to start with
    published: str  # its address, if it has one
    renamed: dict[str, str]  # what the model's server calls its parts, if that's different


def names(catalog: dict[str, Any], model: str) -> list[str]:
    """The LoRAs that there are for a model."""
    return list(catalog["models"][model].get("loras", {}))


def training(catalog: dict[str, Any], trainer: str) -> tuple[str, list[str]] | None:
    """What a server that trains is making, and the command that comes back to it. training.py notes them."""
    folder = output_folder(catalog) / trainer.removesuffix(TRAINER) / "loras"
    notes = sorted(folder.glob(f"*/{UNFINISHED}"), key=lambda path: path.stat().st_mtime)
    if not trainer.endswith(TRAINER) or not notes:
        return None
    return notes[-1].parent.name, ["train", *json.loads(notes[-1].read_text())["arguments"]]


def find(catalog: dict[str, Any], model: str, asked: str) -> Lora:
    """What `<name>` or `<name>:<strength>` means, on this computer. Complains before anything is rented."""
    name, _, strength = asked.partition(":")
    try:
        how_much = float(strength or 1)
    except ValueError:
        raise ValueError(f"--lora {asked}: write <name> or <name>:<strength>, such as ink:0.8") from None
    if "loras" not in catalog["models"][model]:
        able = [other for other, entry in catalog["models"].items() if "loras" in entry]
        raise ValueError(f"{model} can't use LoRAs (these can: {', '.join(able) or 'none here'})")
    entry = catalog["models"][model]["loras"].get(name)
    if not entry:
        have = ", ".join(names(catalog, model)) or "none"
        raise ValueError(f"{model} has no LoRA {name!r} (it has: {have})")
    file, published = _file(catalog, f"{model}/{name}", entry)
    renamed = catalog["models"][model].get("run", {}).get("lora_names", {})
    _repack(file, renamed)
    return Lora(name, file, how_much, entry.get("begin", ""), published, renamed)


def _file(catalog: dict[str, Any], name: str, entry: dict[str, Any]) -> tuple[Path, str]:
    """The file itself, and its address if it's published. One that is gets copied here once, from the first
    storage that has this version, or else from Hugging Face."""
    source = entry["source"]
    if not is_published(source):
        with working(f"Getting the LoRA {name}"):
            return locate(catalog, name, entry), ""
    folder = CACHE / name / source.rpartition("@")[2]
    if not folder.is_dir():
        folder.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder.parent) as whole, working(f"Getting the LoRA {name}"):
            get_saved(catalog, f"loras/{name}", source, whole) or _download(source, whole)
            Path(whole).rename(folder)
            Path(whole).mkdir()  # for TemporaryDirectory to delete
    files = list(folder.rglob("*.safetensors"))
    if len(files) != 1:
        raise ValueError(
            f"{source} has {len(files)} .safetensors files, and this needs one that has just one"
        )
    maker, _, commit = source.partition("@")
    path = urllib.parse.quote(str(files[0].relative_to(folder)))
    return files[0], f"https://huggingface.co/{maker}/resolve/{commit}/{path}"


def _download(source: str, folder: str) -> None:
    """The same way as `ai backup`, which checks each file."""
    command = [sys.executable, str(SERVERS / "save.py"), "model", source, folder]
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode:
        why = done.stderr.strip().splitlines() or ["it stopped"]
        raise RuntimeError(f"couldn't get {source}: {why[-1]}")


def send(connection: Connection, lora: Lora) -> dict[str, Any]:
    """Make sure that the server has it. Gives what to ask for with each request."""
    start, config = _repack(lora.file, lora.renamed)
    checksum = hashlib.sha256(start)
    with lora.file.open("rb") as file:
        old = _header_size(file)
        file.seek(old)
        while part := file.read(1 << 20):
            checksum.update(part)
        size = len(start) + file.tell() - old
    address = f"{connection.base_url}/incoming/{checksum.hexdigest()[:16]}"
    model = f"{address}/adapter_model.safetensors"
    path = _call(connection, "GET", model)  # sent last
    if not path:
        if not _call(connection, "PUT", f"{address}/adapter_config.json", config):
            raise RuntimeError(f"the server on {connection.backend} can't take LoRAs. Is it an old one?")
        if lora.published:
            rest = {"x-rest": lora.published, "x-skip": str(old), "x-sha256": checksum.hexdigest()}
            with working(f"The model's server is getting {lora.name}"):
                path = _call(connection, "PUT", model, start, rest)
    if not path:  # it's only here, or not published any more
        with lora.file.open("rb") as file, working(f"Sending {lora.name} ({size / 1e6:.0f} MB)"):
            file.seek(old)
            path = _call(connection, "PUT", model, _parts(start, file), {"Content-Length": str(size)})
    return {"name": lora.name, "path": str(Path(path).parent), "scale": lora.strength}


def _header_size(file: BinaryIO) -> int:
    return 8 + int.from_bytes(file.read(8), "little")


def _repack(file: Path, renamed: dict[str, str]) -> tuple[bytes, bytes]:
    """The same file as the PEFT library would write it, which is what vLLM reads: the new beginning, with
    the names of its parts, and adapter_config.json. The numbers, which are the rest, stay as they are."""
    problem = f"{file} isn't a LoRA that this can use"
    with file.open("rb") as content:
        size = _header_size(content)
        if size > min(file.stat().st_size, 50_000_000):
            raise ValueError(f"{problem}: it isn't a .safetensors file")
        try:
            parts = json.loads(content.read(size - 8))
        except ValueError:
            raise ValueError(f"{problem}: it isn't a .safetensors file") from None
    parts.pop("__metadata__", None)
    named, modules, ranks = {}, set(), set()
    for name, part in parts.items():
        half = next((half for half in HALVES if name.endswith(half)), None)
        if not half or name.startswith("lora_"):  # another kind, or names with nothing between their parts
            raise ValueError(f"{problem}: it has a part called {name}. Look for one made with ai-toolkit")
        module = BEFORE.sub("", name.removesuffix(half))
        for theirs, ours in renamed.items():
            if module.endswith(f".{theirs}"):
                module = module.removesuffix(theirs) + ours
                break
        named[f"base_model.model.{module}{HALVES[half]}"] = part
        # The end of its name, and what's before that if it's only a number.
        modules.add(re.search(r"[^.]+(\.\d+)?$", module)[0])
        ranks.add(part["shape"][0 if HALVES[half] == ".lora_A.weight" else 1])
    if not named:
        raise ValueError(f"{problem}: it's empty")
    rank = max(ranks)  # the same number for both means: at the strength it was made with
    config = {"peft_type": "LORA", "r": rank, "lora_alpha": rank, "target_modules": sorted(modules)}
    header = json.dumps(named).encode()
    header += b" " * (-len(header) % 8)
    return len(header).to_bytes(8, "little") + header, json.dumps(config).encode()


def _parts(start: bytes, file: BinaryIO) -> Iterator[bytes]:
    yield start
    while part := file.read(1 << 20):
        yield part


def _call(
    connection: Connection,
    method: str,
    address: str,
    content: bytes | Iterator[bytes] | None = None,
    headers: dict[str, str] | None = None,
) -> str:
    """Where the file is on the server, or nothing if it isn't there or can't be."""
    headers = {"Authorization": f"Bearer {connection.api_key}"} | (headers or {})
    try:
        request = urllib.request.Request(address, content, headers, method=method)
        with urllib.request.urlopen(request, timeout=600) as response:
            return response.read().decode()
    except urllib.error.HTTPError as error:
        if error.code in (404, 405, 502):
            return ""
        raise RuntimeError(f"{connection.backend} refused the LoRA: {error}") from None
    except OSError as error:
        raise RuntimeError(f"couldn't send the LoRA to {connection.base_url} ({error})") from None
