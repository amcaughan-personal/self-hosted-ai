"""How each agent is told about a connection.

Every agent gets the standard variables: OPENAI_BASE_URL, OPENAI_API_KEY and OPENAI_MODEL. One
that reads them (run-task, or anything built on an OpenAI SDK) needs nothing here. One with its own
configuration format gets an adapter, the only place that knows the format.
"""

import json
from collections.abc import Callable

from connect.catalog import Connection

Launch = tuple[list[str], dict[str, str]]  # the command to run, and variables to set for it


def launch(command: list[str], connection: Connection) -> Launch:
    env = {
        "OPENAI_BASE_URL": connection.base_url,
        "OPENAI_API_KEY": connection.api_key,
        "OPENAI_MODEL": connection.model_id,
    }
    if adapter := ADAPTERS.get(command[0]):
        command, extra = adapter(command, connection)
        env |= extra
    return command, env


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
