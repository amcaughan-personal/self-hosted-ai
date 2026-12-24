"""`--lora`, from the file on this computer to what vLLM would read on the server."""

import asyncio
import hashlib
import io
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from connect import __main__ as cli
from connect import lora, storage
from connect.catalog import Connection, load_catalog
from connect.serving import INCOMING
from connect.session import Session
from connect.storage import is_published

sys.path.insert(0, str(INCOMING.parent))
import incoming  # noqa: E402

LAYER = "layers.0.attention"


def write(folder, parts, name="ink", model="painter"):
    """A .safetensors file, with four bytes for each part."""
    header, content = {"__metadata__": {"made": "here"}}, b""
    for at, (part, shape) in enumerate(parts.items()):
        header[part] = {"dtype": "BF16", "shape": shape, "data_offsets": [at * 4, at * 4 + 4]}
        content += bytes([at]) * 4
    text = json.dumps(header).encode()
    file = folder / name / f"{model}.safetensors"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(len(text).to_bytes(8, "little") + text + content)
    return file


def pair(module, down="lora_A", up="lora_B"):
    return {f"{module}.{down}.weight": [2, 9], f"{module}.{up}.weight": [9, 2]}


@pytest.fixture
def catalog(tmp_path):
    loras = {
        name: {"folder": tmp_path, "source": str(tmp_path / f"loras/{name}/painter.safetensors")}
        for name in ("alpha", "empty", "ink", "kohya", "lost", "text")
    }
    loras["ink"]["begin"] = "In ink."
    painter = {"makes": "images", "loras": loras, "hosted": {"ec2": {"id": "painter"}}}
    backends = {"ec2": {"base_url": "http://localhost:1/v1"}}
    return {"backends": backends, "models": {"painter": painter, "plain": {"makes": "images"}}}


@pytest.fixture
def server(monkeypatch, tmp_path):
    """The real incoming.py, in front of a server that answers 404, and what it was asked."""
    monkeypatch.setattr(incoming, "FOLDER", tmp_path / "server")
    asked = []

    async def other(scope, receive, send):
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    class Handler(BaseHTTPRequestHandler):
        app = incoming.Incoming(other)

        def do_GET(self):
            asked.append(self.command)
            left = [int(self.headers.get("Content-Length", 0))]

            async def receive():
                part = self.rfile.read(min(left[0], 100))
                left[0] -= len(part)
                return {"type": "http.request", "body": part, "more_body": left[0] > 0}

            async def send(message):
                if "status" in message:
                    self.send_response(message["status"])
                    self.end_headers()
                else:
                    self.wfile.write(message["body"])

            headers = [(name.lower().encode(), value.encode()) for name, value in self.headers.items()]
            scope = {"type": "http", "method": self.command, "path": self.path, "headers": headers}
            asyncio.run(type(self).app(scope, receive, send))

        do_PUT = do_GET

        def log_message(self, *_):
            pass

    http = ThreadingHTTPServer(("localhost", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield http, Handler, asked
    http.shutdown()
    http.server_close()


def connect(http):
    return Connection("painter", "ec2", f"http://localhost:{http.server_port}/v1", "painter", 0, "key")


@pytest.mark.parametrize("before", ["", "diffusion_model.", "transformer.", "base_model.model."])
@pytest.mark.parametrize("halves", [("lora_A", "lora_B"), ("lora_down", "lora_up")])
def test_the_server_gets_it_once_as_vllm_reads_it(catalog, server, tmp_path, before, halves):
    parts = pair(f"{before}{LAYER}.to_q", *halves) | pair(f"{before}{LAYER}.to_out.0", *halves)
    write(tmp_path / "loras", parts)
    http, _, asked = server
    for _ in range(2):
        found = lora.send(connect(http), lora.find(catalog, "painter", "ink:0.5"))
    assert asked == ["GET", "PUT", "PUT", "GET"]
    assert (found["name"], found["scale"]) == ("ink", 0.5)

    folder = Path(found["path"])
    assert sorted(f.name for f in folder.iterdir()) == ["adapter_config.json", "adapter_model.safetensors"]
    config = json.loads((folder / "adapter_config.json").read_text())
    assert (config["r"], config["lora_alpha"], config["target_modules"]) == (2, 2, ["to_out.0", "to_q"])
    content = (folder / "adapter_model.safetensors").read_bytes()
    size = int.from_bytes(content[:8], "little")
    header = json.loads(content[8 : 8 + size])
    assert list(header) == [
        f"base_model.model.{LAYER}.{module}.lora_{half}.weight"
        for module in ("to_q", "to_out.0")
        for half in "AB"
    ]
    for at, part in enumerate(header.values()):  # each still has its own numbers
        start, end = part["data_offsets"]
        assert content[8 + size :][start:end] == bytes([at]) * 4


def test_a_server_that_cannot_take_one_says_so(catalog, server, tmp_path):
    write(tmp_path / "loras", pair(f"{LAYER}.to_q"))
    http, handler, asked = server
    handler.app = handler.app.app
    with pytest.raises(RuntimeError, match="can't take LoRAs"):
        lora.send(connect(http), lora.find(catalog, "painter", "ink"))
    assert asked == ["GET", "PUT"]  # and not the big file


def test_what_cannot_be_used_is_refused_before_a_machine_is_rented(catalog, tmp_path):
    folder = tmp_path / "loras"
    write(folder, pair(f"{LAYER}.to_q"))
    write(folder, {"lora_unet_layers_0.lora_down.weight": [2, 9]}, "kohya")
    write(folder, pair(f"{LAYER}.to_q") | {f"{LAYER}.alpha": []}, "alpha")
    write(folder, {}, "empty")
    write(folder, {}, "text").write_text("not one of these")
    for asked, problem in {
        "none": "it has: alpha, empty, ink, kohya, lost, text",
        "lost": "it isn't there",
        "ink:strong": "ink:0.8",
        "kohya": "ai-toolkit",
        "alpha": "ai-toolkit",
        "empty": "it's empty",
        "text": "isn't a .safetensors",
    }.items():
        with pytest.raises(ValueError, match=problem):
            lora.find(catalog, "painter", asked)
    with pytest.raises(ValueError, match="plain can't use LoRAs .these can: painter"):
        lora.find(catalog, "plain", "ink")


@pytest.mark.parametrize(
    "path", ["/v1/incoming/a/../b", "/v1/incoming/../b", "/v1/incoming/a/.b", "/v1/incoming/a/b/c"]
)
def test_the_server_only_writes_in_its_own_folder(path):
    assert not incoming.ADDRESS.fullmatch(path)


def test_half_a_file_is_not_kept(tmp_path):
    messages = iter([{"type": "http.request", "body": b"a", "more_body": True}, {"type": "http.disconnect"}])

    async def receive():
        return next(messages)

    asyncio.run(incoming.keep(tmp_path / "a/file", receive, {}))
    assert not list((tmp_path / "a").iterdir())


def test_ai_image_asks_for_it(catalog, server, tmp_path, monkeypatch):
    write(tmp_path / "loras", pair(f"{LAYER}.to_q"))
    made = []
    monkeypatch.setattr(cli, "_maker", lambda *_: connect(server[0]))
    monkeypatch.setattr(
        cli.image, "make", lambda connection, prompt, *_: made.append((connection.settings, prompt)) or []
    )
    cli._image(catalog, "painter", "ec2", ["a fox", "--lora", "ink"], tmp_path)
    assert made[0][0]["lora"]["name"] == "ink" and made[0][1] == "In ink. a fox"


def test_a_session_offers_the_ones_that_there_are(catalog, tmp_path):
    write(tmp_path / "loras", pair(f"{LAYER}.to_q"))
    made = []
    talk = Session(
        catalog, "images", "painter", "home", tmp_path, lambda a: made.append(a) or [], "new", None, "a"
    )
    assert talk.options["lora"]["values"] == ["none", "alpha", "empty", "ink", "kohya", "lost", "text"]
    for said in ("/lora ink", "/again", "/lora none", "/again"):
        talk._do(said)
    assert made == [["a", "--lora=ink"], ["a"]]


def test_it_comes_from_a_storage_if_one_has_that_version(catalog, tmp_path, monkeypatch):
    """Or else from Hugging Face. Once, either way."""
    monkeypatch.setattr(lora, "CACHE", tmp_path / "cache")
    published = []

    def download(source, folder):
        published.append(source)
        write(Path(folder), pair(LAYER))

    monkeypatch.setattr(lora, "_download", download)
    drive = tmp_path / "drive"
    catalog["storage"] = {"gone": {"at": str(tmp_path / "gone")}, "drive": {"at": str(drive)}}
    first, second = (f"maker/ink@{letter * 40}" for letter in "ab")
    kept = write(drive / "loras/painter", pair(LAYER, "lora_down", "lora_up"))
    (kept.parent / "SAVED.json").write_text(json.dumps({"source": first}))

    catalog["models"]["painter"]["loras"]["ink"]["source"] = first
    for _ in range(2):
        assert lora.find(catalog, "painter", "ink").file.read_bytes() == kept.read_bytes()
        kept.parent.exists() and kept.parent.rename(tmp_path / "unplugged")
        assert not published
        kept = tmp_path / "unplugged" / kept.name
    catalog["models"]["painter"]["loras"]["ink"]["source"] = second
    for _ in range(2):
        lora.find(catalog, "painter", "ink")
    assert published == [second]


def test_a_download_that_fails_leaves_nothing(catalog, tmp_path, monkeypatch):
    monkeypatch.setattr(lora, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(lora, "SERVERS", tmp_path)
    (tmp_path / "save.py").write_text("raise SystemExit('no internet')")
    catalog["models"]["painter"]["loras"]["ink"]["source"] = f"maker/ink@{'a' * 40}"
    with pytest.raises(RuntimeError, match="no internet"):
        lora.find(catalog, "painter", "ink")
    assert not [path for path in (tmp_path / "cache").rglob("*") if path.is_file()]
    assert not list((tmp_path / "cache/painter/ink").iterdir())


def test_every_lora_here_is_an_exact_version_for_a_model_that_can_use_it():
    repo = INCOMING.parents[1]
    catalog = load_catalog(repo)
    for file in repo.glob("models/*/loras/*/lora.toml"):
        model, name = file.parts[-4], file.parts[-2]
        assert name in lora.names(catalog, model)
        if not (file.parent / ".gitignore").exists():  # one of the user's own can be a file
            assert is_published(catalog["models"][model]["loras"][name]["source"])


@pytest.mark.parametrize("problem", ["", "gone", "another file"])
def test_the_server_gets_a_published_one_itself(catalog, server, tmp_path, monkeypatch, problem):
    """Or else it's sent from here."""
    monkeypatch.setattr(lora, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(lora, "_download", lambda _, folder: write(Path(folder), pair(f"{LAYER}.to_q")))
    catalog["models"]["painter"]["loras"]["ink"]["source"] = f"maker/ink@{'a' * 40}"
    found = lora.find(catalog, "painter", "ink")
    fetched, http = [], server[0]
    real = urllib.request.urlopen

    def urlopen(request, timeout):
        if not request.full_url.startswith("https://"):
            return real(request, timeout=timeout)
        fetched.append(request.full_url)
        if problem == "gone":
            raise urllib.error.URLError("it isn't there")
        skip = int(request.headers["Range"].removeprefix("bytes=").removesuffix("-"))
        return io.BytesIO(found.file.read_bytes()[skip:] + problem.encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    folder = Path(lora.send(connect(http), found)["path"])
    assert fetched == [f"https://huggingface.co/maker/ink/resolve/{'a' * 40}/ink/painter.safetensors"]
    content = (folder / "adapter_model.safetensors").read_bytes()
    assert content.endswith(b"\0\0\0\0\1\1\1\1")
    assert server[2] == ["GET", "PUT", "PUT"] + (["PUT"] if problem else [])
    assert len(list(folder.iterdir())) == 2


def test_a_source_can_name_a_storage(tmp_path):
    (tmp_path / "ink.safetensors").write_text("ink")
    catalog = {"storage": {"mine": {"at": str(tmp_path)}}}
    entry = {"folder": tmp_path / "elsewhere", "source": "mine:ink.safetensors"}
    assert storage.locate(catalog, "painter/ink", entry) == tmp_path / "ink.safetensors"
    right = hashlib.sha256(b"ink").hexdigest()
    assert storage.locate(catalog, "painter/ink", entry | {"sha256": right})
    with pytest.raises(ValueError, match="isn't the file that its sha256 is for"):
        storage.locate(catalog, "painter/ink", entry | {"sha256": "0" * 64})
    with pytest.raises(ValueError, match="there's: huggingface, mine"):
        storage.locate(catalog, "painter/ink", entry | {"source": "moon:ink.safetensors"})


def test_one_in_a_bucket_is_copied_here_until_it_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "CACHE", tmp_path / "cache")
    bucket, copied = {"etag": '"one"', "text": "first"}, []

    def aws(*arguments, **_):
        if arguments[0] == "s3api":
            assert arguments[arguments.index("--key") + 1] == "ai/loras/ink.safetensors"
            return bucket["etag"]
        copied.append(arguments[-2])
        Path(arguments[-1]).write_text(bucket["text"])

    monkeypatch.setattr(storage, "aws", aws)
    catalog = {"storage": {"s3": {"at": "s3://bucket/ai"}}}
    entry = {"folder": tmp_path, "source": "s3:loras/ink.safetensors"}
    for _ in range(2):
        assert storage.locate(catalog, "painter/ink", entry).read_text() == "first"
    assert copied == ["s3://bucket/ai/loras/ink.safetensors"]
    bucket |= {"etag": '"two"', "text": "second"}
    assert storage.locate(catalog, "painter/ink", entry).read_text() == "second"


def test_huggingface_can_be_named_too(tmp_path):
    (tmp_path / "config.toml").write_text("")
    for folder, file in {"": "model", "loras/ink/": "lora"}.items():
        (tmp_path / "models/painter" / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / "models/painter" / folder / f"{file}.toml").write_text(
            ("[run]\nloras = true\n" if file == "model" else "")
            + f'source = "huggingface:maker/ink@{"a" * 40}"\n'
        )
    painter = load_catalog(tmp_path)["models"]["painter"]
    assert is_published(painter["run"]["source"]) and is_published(painter["loras"]["ink"]["source"])


def test_parts_get_the_names_that_the_models_server_has(tmp_path):
    names = load_catalog(INCOMING.parents[1])["models"]["wan2.2-5b"]["run"]["lora_names"]
    parts = pair("diffusion_model.blocks.0.self_attn.q") | pair("diffusion_model.blocks.0.cross_attn.o")
    parts |= pair("diffusion_model.blocks.10.ffn.0") | pair("diffusion_model.blocks.0.ffn.2")
    parts |= pair("transformer.blocks.0.attn1.to_out.0") | pair("transformer.blocks.0.attn2.to_k")
    start, config = lora._repack(write(tmp_path, parts), names)
    modules = {
        name.removeprefix("base_model.model.").rpartition(".lora_")[0] for name in json.loads(start[8:])
    }
    assert modules == {
        *("blocks.0.attn1.to_q", "blocks.0.attn2.to_out", "blocks.10.ffn.net_0.proj", "blocks.0.ffn.net_2"),
        *("blocks.0.attn1.to_out", "blocks.0.attn2.to_k"),
    }
    assert json.loads(config)["target_modules"] == ["net_2", "proj", "to_k", "to_out", "to_q"]
