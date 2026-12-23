"""How each agent is told about a connection.

Every agent gets the standard variables: OPENAI_BASE_URL, OPENAI_API_KEY and OPENAI_MODEL. One
that reads them (run-task, or anything built on an OpenAI SDK) needs nothing here. One with its own
configuration format gets an adapter, the only place that knows the format.
"""

import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from connect.catalog import Connection

Launch = tuple[list[str], dict[str, str]]  # the command to run, and variables to set for it


def launch(command: list[str], connection: Connection) -> Launch:
    env = {
        "OPENAI_BASE_URL": connection.base_url,
        "OPENAI_API_KEY": connection.api_key,
        "OPENAI_MODEL": connection.model_id,
    }
    if connection.price:
        env["AI_PRICE"] = json.dumps(connection.price)  # for run-task, to say what it cost
    if adapter := ADAPTERS.get(command[0]):
        command, extra = adapter(command, connection)
        env |= extra
    return command, env


def launch_task(
    agent: str, task: Path, prompt: str, workspace: Path, own_data: Path, connection: Connection
) -> Launch:
    """Run one task to the end on its own, for `ai drill`. The command is started in the workspace;
    own_data is a folder for whatever the agent itself keeps."""
    match agent:
        case "run-task":
            return launch(["run-task", str(task), "--workspace", str(workspace)], connection)
        case "opencode":
            command, env = launch(["opencode", "run", prompt], connection)
            # Nobody is watching, so it may only work on files in the workspace: no commands, no web.
            config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
            config["permissions"] = [{"action": "*", "resource": "*", "effect": "deny"}] + [
                {"action": action, "resource": "*", "effect": "allow"}
                for action in ("read", "edit", "glob", "grep", "list")
            ]
            # Its own settings and sessions: yours don't change the result, runs side by side don't
            # collide, and the drill stays out of your history.
            folders = {f"XDG_{kind}_HOME": str(own_data / kind) for kind in ("CONFIG", "DATA", "STATE")}
            # Not mise's, which would no longer find the OpenCode that it installed.
            usual = {"CONFIG": ".config", "DATA": ".local/share", "STATE": ".local/state"}
            for kind, place in usual.items():
                base = os.environ.get(f"XDG_{kind}_HOME") or Path.home() / place
                folders[f"MISE_{kind}_DIR"] = os.environ.get(f"MISE_{kind}_DIR") or str(Path(base, "mise"))
            return command, env | folders | {"OPENCODE_CONFIG_CONTENT": json.dumps(config)}
        case _:
            raise ValueError(f"the drill doesn't know how to run {agent!r} (it knows: run-task, opencode)")


def _cost(price: dict[str, float]) -> dict[str, Any]:
    """In OpenCode's format. Kept tokens cost as much as any others, unless the price says otherwise."""
    kept = {
        "read": price.get("cache_read", price["input"]),
        "write": price.get("cache_write", price["input"]),
    }
    return {"input": price["input"], "output": price["output"], "cache": kept}


def _opencode(command: list[str], connection: Connection) -> Launch:
    """OpenCode 2 (https://opencode.ai/docs/config). Adds to your own OpenCode settings."""
    config = {
        "model": f"{connection.backend}/{connection.model}",
        "providers": {
            connection.backend: {
                "package": "@opencode/ai/providers/openai-compatible",
                "settings": {
                    "baseURL": connection.base_url,
                    "apiKey": "{env:OPENAI_API_KEY}",
                    # A model on a CPU can take minutes to start answering.
                    "timeout": False,
                    "headerTimeout": False,
                },
                "models": {
                    connection.model: {
                        "modelID": connection.model_id,
                        "limit": {
                            "context": connection.context,
                            "output": min(16_384, connection.context // 4),
                        },
                        # So that it shows what a session has cost.
                        **({"cost": _cost(connection.price)} if connection.price else {}),
                    }
                },
            }
        },
        # Only the chosen backend: nothing falls back to a provider you didn't pick.
        "policies": [
            {"action": "provider.use", "resource": "*", "effect": "deny"},
            {"action": "provider.use", "resource": connection.backend, "effect": "allow"},
        ],
        "share": "disabled",
        "update": "disable",
    }
    # Standalone: OpenCode's shared background service would keep the first run's connection.
    return [command[0], "--standalone", *command[1:]], {"OPENCODE_CONFIG_CONTENT": json.dumps(config)}


ADAPTERS: dict[str, Callable[[list[str], Connection], Launch]] = {"opencode": _opencode}
