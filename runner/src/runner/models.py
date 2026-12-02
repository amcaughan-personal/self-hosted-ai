"""Turn a name from models.yaml into a Strands model.

Each entry has a `provider`, which says how to reach the model:

- `bedrock`: Amazon Bedrock, with the AWS credentials of whoever runs the task. Keys:
  `model_id` (a model or inference profile ID), optional `region` (default: the AWS session's).
- `openai-compatible`: any server that speaks the OpenAI chat API: OpenAI itself, Ollama,
  vLLM, and most other hosts. Keys: `base_url`, `model_id`, optional `api_key_env` (the
  environment variable holding the key; servers of our own need none).
"""

import os
from pathlib import Path
from typing import Any

import yaml
from strands.models import Model
from strands.models.bedrock import BedrockModel
from strands.models.openai import OpenAIModel


def load_models(path: Path) -> dict[str, dict[str, Any]]:
    return yaml.safe_load(path.read_text())


def build_model(name: str, models: dict[str, dict[str, Any]]) -> Model:
    if name not in models:
        raise ValueError(f"no model {name!r} in models.yaml (have: {', '.join(sorted(models))})")
    entry = models[name]
    match entry.get("provider"):
        case "bedrock":
            return BedrockModel(model_id=entry["model_id"], region_name=entry.get("region"))
        case "openai-compatible":
            key_env = entry.get("api_key_env")
            api_key = os.environ[key_env] if key_env else "none"
            return OpenAIModel(
                client_args={"base_url": entry["base_url"], "api_key": api_key},
                model_id=entry["model_id"],
            )
        case provider:
            raise ValueError(f"model {name!r}: unknown provider {provider!r}")
