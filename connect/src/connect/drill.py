"""The swap drill: run the same tasks on every model, on every backend, and check the results.

It's the proof that switching works, and what each switch costs in quality and time. A task can be
drilled if its task.toml says what it should produce:

    [expect]
    "hi.txt" = "hi"

Each run starts in an empty folder holding a copy of the task's files/ (if it has any). It passes if
every expected file ends up with the expected content (.json files are compared as data). Files are
only ever read: nothing a model wrote is executed.
"""

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Any

from connect.agents import launch_task
from connect.catalog import Connection, dollars, makes
from connect.where import places, resolve


@dataclass(frozen=True)
class Result:
    model: str
    backend: str
    task: str
    seconds: float
    problem: str = ""  # empty when it passed
    cost: float | None = None  # dollars, if it charges by the token and the agent says how many it used


def find_tasks(directory: Path, names: list[str]) -> list[Path]:
    tasks = {path.parent.name: path.parent for path in sorted(directory.glob("*/task.toml"))}
    if unknown := set(names) - set(tasks):
        raise ValueError(f"no task {', '.join(sorted(unknown))} in {directory} (have: {', '.join(tasks)})")
    chosen = [tasks[name] for name in names or tasks]
    return [task for task in chosen if names or "expect" in _spec(task)]


def connections(
    catalog: dict[str, Any], model: str | None, backend: str | None
) -> tuple[list[Connection], list[str]]:
    """Every model and backend that match and answer, and why the others were skipped."""
    ready, skipped = [], []
    for name in [model] if model else catalog["models"]:
        if (made := makes(catalog, name)) != "text":
            if model:
                skipped.append(f"{name}: it makes {made}, so it can't do the drill's tasks")
            continue
        found = places(catalog, name) if name in catalog["models"] else {}
        for place in [backend] if backend else found or [None]:
            if not model and place not in found:
                continue
            try:
                connection = resolve(catalog, name, place)
                _reach(connection)
                ready.append(connection)
            except (ValueError, RuntimeError, OSError) as error:
                skipped.append(f"{name} on {place}: {error}")
    return ready, skipped


def drill(agent: str, tasks: list[Path], ready: list[Connection], timeout: int) -> Iterator[list[Result]]:
    """Each connection's results. Connections run side by side, and the tasks on each in turn."""
    with ThreadPoolExecutor() as pool:
        yield from pool.map(lambda c: [run(agent, task, c, timeout) for task in tasks], ready)


def run(agent: str, task: Path, connection: Connection, timeout: int) -> Result:
    spec = _spec(task)
    with tempfile.TemporaryDirectory(prefix="drill-") as folder:
        workspace, own_data = Path(folder, "workspace"), Path(folder, "agent")
        workspace.mkdir()
        if (task / "files").is_dir():
            shutil.copytree(task / "files", workspace, dirs_exist_ok=True)
        command, env = launch_task(agent, task.resolve(), spec["prompt"], workspace, own_data, connection)
        start, cost = time.monotonic(), None
        try:
            done = subprocess.run(
                command,
                cwd=workspace,
                env=os.environ | env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            used = re.search(r"^--- tokens: (\d+) in, (\d+) out", done.stdout, re.MULTILINE)
            if used and connection.price:
                cost = dollars(connection.price, int(used[1]), int(used[2]))
            problem = check(workspace, spec.get("expect", {}))
            if done.returncode and problem:
                last_line = (done.stderr.strip() or done.stdout.strip()).splitlines()[-1:]
                problem = f"{agent} failed: {' '.join(last_line)[:200]}"
        except subprocess.TimeoutExpired:
            problem = f"stopped after {timeout}s"
        return Result(
            connection.model, connection.backend, task.name, time.monotonic() - start, problem, cost
        )


def check(workspace: Path, expect: dict[str, Any]) -> str:
    """What's wrong with the first file that isn't as expected, or nothing."""
    for name, wanted in expect.items():
        path = workspace / name
        if path.is_symlink() or not path.is_file():
            return f"no {name}"
        text = path.read_text(errors="replace")
        if name.endswith(".json"):
            try:
                found = json.loads(text)
            except json.JSONDecodeError:
                return f"{name} isn't valid JSON"
            if found != wanted:
                return f"{name} has {json.dumps(found)}"[:200]
        else:
            lines = zip_longest(text.strip().splitlines(), wanted.strip().splitlines())
            for number, (found, line) in enumerate(lines, start=1):
                if found != line:
                    return f"{name} line {number} is {found!r}, not {line!r}"[:200]
    return ""


def _spec(task: Path) -> dict[str, Any]:
    return tomllib.loads((task / "task.toml").read_text())


def _reach(connection: Connection) -> None:
    """Fails if nothing answers at the backend's address. Any answer will do, even a refusal."""
    try:
        urllib.request.urlopen(f"{connection.base_url}/models", timeout=5).close()
    except urllib.error.HTTPError:
        pass
    except urllib.error.URLError as error:
        raise OSError(f"nothing answers at {connection.base_url} ({error.reason})") from None
