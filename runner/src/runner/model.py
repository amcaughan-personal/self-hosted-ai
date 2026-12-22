"""The model on the other end of the connection."""

import os
import sys
from typing import Any

from strands.models.openai import OpenAIModel


class ChatModel(OpenAIModel):
    """Sends a model's reasoning back to it with each step, which Strands leaves out.

    Models that reason before calling a tool lose track without it: gpt-oss-20b on vLLM often
    writes its next tool call as plain text, which ends the task early.
    """

    @classmethod
    def format_request_messages(cls, messages: Any, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        kept, reasoning = [], []
        for message in messages:
            content = [block for block in message["content"] if "reasoningContent" not in block]
            if not content:
                continue
            kept.append({**message, "content": content})
            if message["role"] == "assistant":
                thoughts = [b["reasoningContent"] for b in message["content"] if "reasoningContent" in b]
                reasoning.append("".join(t.get("reasoningText", {}).get("text", "") for t in thoughts))

        formatted = super().format_request_messages(kept, *args, **kwargs)
        replies = [message for message in formatted if message["role"] == "assistant"]
        for reply, thought in zip(replies, reasoning, strict=True):
            if thought:
                reply["reasoning"] = thought
        return formatted


def connected_model() -> ChatModel:
    missing = [v for v in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL") if not os.environ.get(v)]
    if missing:
        sys.exit(f"run-task: {', '.join(missing)} not set; start it with `ai run-task ... --model <name>`")
    return ChatModel(
        client_args={"base_url": os.environ["OPENAI_BASE_URL"], "api_key": os.environ["OPENAI_API_KEY"]},
        model_id=os.environ["OPENAI_MODEL"],
    )
