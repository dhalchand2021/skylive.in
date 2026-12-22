"""OpenCode Go's GPT-6 Luna Decision on the Go gateway.

The Go plan serves a Decisions model at the OpenAI Decisions-compatible path
`https://opencode.ai/inference/go/openai/v1/decisions`. It takes the same
request as OpenAI's Decisions API, reads screenshots as input_image parts, and
bills the OpenCode Go key. One stable session id goes with every request.
"""

from __future__ import annotations

from uuid import uuid4

from .openai_decisions import OpenAIDecisions

MODEL = "gpt-6-luna-decision"
BASE_URL = "https://opencode.ai/inference/go/openai/v1"


class OpenCodeGoDecider(OpenAIDecisions):
    def __init__(self, model=MODEL, *, api_key=None, base_url=BASE_URL):
        super().__init__(
            api_key=api_key,
            base_url=base_url,
            model=model,
            name=f"opencode-go:{model}",
            key_env="OPENCODE_API_KEY",
            headers={"x-opencode-session": uuid4().hex},
        )


def create(model, config):
    if model and model != MODEL:
        raise ValueError(f"OpenCode Go decisions requires {MODEL}")
    return OpenCodeGoDecider(
        api_key=config.api_key("opencode-go"),
        base_url=config.base_url("opencode-go") or BASE_URL,
    )
