"""The `runpod` backend on a GPU rented from Runpod, serving one model with servers/pod-boot.sh.

What it rents is a container, not a whole machine, so nothing there can build an image. It starts the image
that the model's Dockerfile begins with, and does the rest of what that says itself.

Its deadline is Runpod's own `stopAt`. No port but SSH's is open, and that takes only keys that `ai` adds.
Uses their API (https://docs.runpod.io/api-reference-v2/overview) and the `ssh` command.
"""

import base64
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import time
import tomllib
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from connect.background import folder
from connect.rented import MAX_HOURS, Machine, NothingRented, Rented, RentError, Size
from connect.serving import SERVERS
from connect.tunnel import OPENED, Tunnel

NAME = "self-hosted-ai-gpu"  # what each is called there
DISK = 200  # GB. It's gone when the container is
DISK_CENTS = 3  # an hour, for that
CUDA = "13.0"  # the oldest that the servers' images start with
GONE = ("EXITED", "TERMINATED")  # no longer costs anything
KEY_FILE = Path(".runpod/config.toml")  # where Runpod's own command keeps the key
# So that one whose real deadline couldn't be set still ends. It's later than any real one can be.
LAST_RESORT = MAX_HOURS + 1


class Problem(RentError):
    """What Runpod's API said, or that it said nothing (0)."""

    def __init__(self, status: int, text: str) -> None:
        super().__init__(f"Runpod: {text}")
        self.status = status


class Runpod(Rented):
    name = "runpod"
    what = "a Runpod GPU"
    company = "Runpod"
    # By their ID there. All as new as AWS's: older ones can't use FP8 models as they are.
    sizes = [
        Size("NVIDIA L4", 24, 16, 69 + DISK_CENTS),
        Size("NVIDIA L40S", 48, 64, 109 + DISK_CENTS),
        Size("NVIDIA RTX 6000 Ada Generation", 48, 64, 109 + DISK_CENTS),
    ]

    def machines(self) -> list[Machine]:
        if not _key():
            if self.background.noted():
                raise RentError(f"one was rented, but there's no key to ask Runpod about it. {_no_key()}")
            return []  # it isn't used here
        return [
            Machine(pod["id"], pod["gpu"]["id"], (pod["env"] or {}).get("MODEL", "?"), pod["createdAt"])
            for pod in _pods()
            if pod["status"] not in GONE
        ]

    def start(self, model: str, size: Size, serving: str) -> Machine:
        for pod in _pods():
            if pod["status"] in GONE:  # stopped at its deadline. It's empty, and costs nothing
                _ask("DELETE", f"/pods/{pod['id']}")
        image, files = _boot_files(model, serving)
        wanted = {
            "name": NAME,
            "image": image,
            "entrypoint": ["bash", "-c"],
            "cmd": [
                'mkdir -p /opt/ai && base64 -d <<<"$BOOT" | tar -xz -C /opt/ai && exec bash /opt/ai/boot.sh'
            ],
            "env": {"MODEL": model, "BOOT": files},
            "disk": DISK,
            "ports": ["22/tcp"],
            "cloud": "SECURE",  # their own data centres, not other people's computers
            "stopAt": _time(time.time() + LAST_RESORT * 3600),
            "restarts": {"policy": "NEVER", "terminateOnExit": True},
        }
        problem = ""
        for other in [size, *(s for s in self.sizes if s != size and _as_good(s, size))]:
            wanted["gpu"] = {
                "id": other.type,
                "count": 1,
                "minRamPerGpu": other.memory,
                "minCudaVersion": CUDA,
            }
            try:
                pod = _create(wanted)
            except Problem as error:
                if error.status in (401, 402, 409, 413, 422):  # another GPU wouldn't help
                    raise NothingRented(str(error)) from None
                if error.status not in (400, 403):
                    raise
                problem = str(error)
                continue
            if pod["cost"] * 100 > other.cents:  # nobody agreed to that. The caller deletes it
                price = f"${pod['cost']:.2f} an hour, not ${(other.cents - DISK_CENTS) / 100:.2f}"
                raise RentError(f"Runpod now wants {price}, for {other.type}: change it in runpod.py")
            return Machine(pod["id"], other.type, model, pod["createdAt"])
        raise NothingRented(f"Runpod has no free {size.type} right now; try again later ({problem})")

    def delete(self, machines: list[Machine]) -> None:
        for machine in machines:
            try:
                _ask("DELETE", f"/pods/{machine.id}")
            except Problem as error:
                if error.status != 404:
                    raise

    def deadline(self, machine: Machine) -> float | None:
        stop = _ask("GET", f"/pods/{machine.id}")["stopAt"]
        at = datetime.fromisoformat(stop).timestamp() if stop else None
        return None if not at or at > time.time() + MAX_HOURS * 3600 + 60 else at

    def set_deadline(self, machine: Machine, deadline: float) -> None:
        _ask("PATCH", f"/pods/{machine.id}", {"stopAt": _time(deadline)})

    def connect(self, machine: Machine, port: int) -> Tunnel:
        forward = ["-N", "-L", f"127.0.0.1:{port}:127.0.0.1:8000", "-o", "ExitOnForwardFailure=yes"]
        forward += ["-o", "PermitLocalCommand=yes", "-o", f"LocalCommand=echo {OPENED}"]
        return Tunnel(machine, self.machines, lambda: _ssh(machine, *forward))

    def stage(self, machine: Machine) -> str:
        try:
            said = _run(machine, "tail -n 1 /opt/ai/stages")
        except Problem as error:  # its status says it's running even while it gets the image
            return "getting the server" if error.status == 409 else ""
        except RentError:
            return ""
        return said.strip().removeprefix("stage: ")

    def shell(self, machine: Machine) -> None:
        command = _ssh(machine)
        os.execvp(command[0], command)

    def check_tools(self) -> None:
        if not _key():
            raise RentError(_no_key())
        if not shutil.which("ssh"):
            raise RentError("connecting to it needs `ssh`: install OpenSSH")


def _as_good(other: Size, size: Size) -> bool:
    return other.cents <= size.cents and other.gpu_memory >= size.gpu_memory and other.memory >= size.memory


# --- Their API


def _key() -> str:
    if key := os.environ.get("RUNPOD_API_KEY"):
        return key
    try:
        saved = tomllib.loads((Path.home() / KEY_FILE).read_text())
    except OSError, ValueError:
        return ""
    return next((value for name, value in saved.items() if name.lower() == "apikey"), "")


def _no_key() -> str:
    return (
        "Make a key at https://console.runpod.io/user/credentials that can read and write pods, and put it in"
        f' $RUNPOD_API_KEY, or in ~/{KEY_FILE} as: apikey = "..."'
    )


def _ask(method: str, path: str, body: dict[str, Any] | None = None, once: str = "") -> Any:
    """`once` is a name for this request, so that sending it again can't do it twice."""
    url = os.environ.get("RUNPOD_API_URL", "https://api.runpod.io/v2") + path
    headers = {"Authorization": f"Bearer {_key()}", "Content-Type": "application/json", "User-Agent": "ai"}
    headers |= {"Idempotency-Key": once} if once else {}
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data, headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        try:
            said = json.loads(error.read())
            text = "; ".join([said["detail"], *said.get("errors", [])])
        except ValueError, KeyError, TypeError:
            text = f"error {error.code}"
        raise Problem(error.code, text) from None
    except (OSError, ValueError) as error:
        raise Problem(0, f"no answer ({error})") from None


def _create(wanted: dict[str, Any]) -> dict[str, Any]:
    once = str(uuid.uuid4())
    for wait in (2, 5, 10, 0):
        try:
            return _ask("POST", "/pods", wanted, once)
        except Problem as error:
            if not wait or 0 < error.status < 500 and error.status != 429:
                raise
        time.sleep(wait)
    raise AssertionError


def _pods() -> list[dict[str, Any]]:
    return [pod for pod in _ask("GET", "/pods")["pods"] if pod["name"] == NAME]


def _run(machine: Machine, script: str, *arguments: str) -> str:
    command = {"command": ["sh", "-c", script, "sh", *arguments], "timeoutSeconds": 20}
    done = _ask("POST", f"/pods/{machine.id}/exec", command)
    if done["exitCode"] != 0:
        raise RentError(done["stderr"].strip() or "it isn't ready")
    return done["stdout"]


def _time(moment: float) -> str:
    return (datetime.fromtimestamp(0, UTC) + timedelta(seconds=int(moment))).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- Getting in


def _ssh(machine: Machine, *options: str) -> list[str]:
    """The command. Runpod's API gives the container our key, and us its key, so neither end can be faked."""
    key, known = folder() / "runpod.key", folder() / "runpod.known"
    if not key.exists():
        command = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "ai", "-f", str(key)]
        subprocess.run(command, check=True, stdin=subprocess.DEVNULL)
    ours = key.with_suffix(".key.pub").read_text().strip()
    theirs = _run(
        machine,
        "[ -e /opt/ai/way-in ] && mkdir -p -m 700 /root/.ssh && cd /root/.ssh && touch authorized_keys"
        ' && { grep -qxF "$1" authorized_keys || echo "$1" >>authorized_keys; }'
        " && cat /etc/ssh/ssh_host_ed25519_key.pub",
        ours,
    )
    known.write_text(f"{machine.id} {' '.join(theirs.split()[:2])}\n")
    if not (at := _ask("GET", f"/pods/{machine.id}")["ssh"]["direct"]):
        raise RentError("it has no address yet")
    settings = {
        "IdentitiesOnly": "yes",
        "BatchMode": "yes",
        "UserKnownHostsFile": str(known),
        "HostKeyAlias": machine.id,
        "StrictHostKeyChecking": "yes",
        "ConnectTimeout": "15",
        "ServerAliveInterval": "15",
    }
    chosen = [part for name, value in settings.items() for part in ("-o", f"{name}={value}")]
    # -F none: nothing in your own ~/.ssh/config applies.
    return [
        "ssh",
        "-F",
        "none",
        "-i",
        str(key),
        *chosen,
        *options,
        "-p",
        str(at["port"]),
        f"root@{at['host']}",
    ]


# --- What it runs


def _boot_files(model: str, serving: str) -> tuple[str, str]:
    """The image to start, and the files to put in it."""
    said = dict(line.split("=", 1) for line in serving.splitlines())
    [source], options = shlex.split(said["source"]), shlex.split(said["options"][1:-1])
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as tar:

        def add(name: str, content: bytes) -> None:
            entry = tarfile.TarInfo(name)
            entry.size, entry.mode = len(content), 0o644
            tar.addfile(entry, io.BytesIO(content))

        dockerfile = ""
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(said["files"]))) as theirs:
            for member in theirs.getmembers():
                content = theirs.extractfile(member).read()  # ty: ignore
                if member.name == "Dockerfile":
                    dockerfile = content.decode()
                add(f"files/{member.name}", content)
        image, setup = as_script(dockerfile, model, source, options)
        add("setup.sh", setup.encode())
        add("boot.sh", (SERVERS / "pod-boot.sh").read_bytes())
        add("stop-when-idle.sh", (SERVERS / "stop-when-idle.sh").read_bytes())
    return image, base64.b64encode(packed.getvalue()).decode()


def as_script(dockerfile: str, model: str, source: str, options: list[str]) -> tuple[str, str]:
    """A Dockerfile as its image, and Bash that does the rest, to run in that as root. It sets `user`, and
    `server`: its command, as gpu.sh gives it. An error for anything that no model's Dockerfile has used."""
    text = re.sub(r"(?m)^\s*#.*\n", "", dockerfile)
    image, start, usual = "", [], []
    lines = ["user=root", f"export NAME={shlex.quote(model)} SOURCE={shlex.quote(source)}"]
    for line in re.sub(r"\\\n", "", text).splitlines():
        if not line.strip():
            continue
        what, _, rest = line.strip().partition(" ")
        rest = rest.strip()
        match what.upper():
            case "FROM" if not image and " " not in rest:
                image = rest
            case "COPY" if not rest.startswith("-"):
                *files, to = rest.split()
                lines.append(f'mkdir -p "{to if to.endswith("/") else os.path.dirname(to)}"')
                lines.append(f'cp -r {" ".join(f"/opt/ai/files/{file}" for file in files)} "{to}"')
            case "ENV":
                pairs = (pair.split("=", 1) for pair in shlex.split(rest))
                lines += [f'export {name}="{value}"' for name, value in pairs]
            case "ARG" if rest in ("NAME", "SOURCE"):
                pass
            case "RUN" if not rest.startswith("-"):
                lines.append(f'as "$user" sh -c {shlex.quote(rest)}')
            case "WORKDIR":
                lines.append(f'mkdir -p "{rest}" && cd "{rest}"')
            case "USER":
                lines.append(f"user={shlex.quote(rest)}")
            case "ENTRYPOINT":
                start = json.loads(rest)
            case "CMD":
                usual = json.loads(rest)
            case "HEALTHCHECK":
                pass
            case _:
                raise RentError(f"{model}'s Dockerfile has something that can't be done on Runpod: {line}")
    if not image or not start:
        raise RentError(f"{model}'s Dockerfile needs one FROM, and an ENTRYPOINT")
    where, _, version = source.partition("@")
    server = [*start, where, "--revision", version, *usual, *options]
    if start[0] == "vllm":  # custom.py can't be told this, but its port isn't open either
        server += ["--host", "127.0.0.1"]
    lines.append(f"server=({shlex.join(server)})")
    return image, "".join(f"{line} || return 1\n" for line in lines)
