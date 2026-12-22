"""xAI (Grok) through its Responses API, streamed.

Spec `xai:<model>` (alias `grok:`), e.g. `xai:grok-4.7`. xAI serves the same
Responses API as OpenAI at https://api.x.ai/v1/responses, with the same
`input_image` parts for frames, so this reuses the OpenAI adapter with xAI's
URL and key. xAI calls its Chat Completions endpoint deprecated, which is why
this does not go through openai_compatible.

`store` stays false, as for OpenAI: xAI keeps requests for 30 days when it is
true, and a planner turn has no reason to be kept.
"""

from __future__ import annotations

from .openai_responses import OpenAIResponses

BASE_URL = "https://api.x.ai/v1"
KEY_ENV = "XAI_API_KEY"


class XAIResponses(OpenAIResponses):
    vendor = "xai"
    label = "xAI"
    key_env = KEY_ENV

    def __init__(self, model: str = "grok-4.7", *, api_key: str | None = None, base_url: str = BASE_URL):
        super().__init__(model, api_key=api_key, base_url=base_url)


def create(model: str, config) -> XAIResponses:
    return XAIResponses(model, api_key=config.api_key("xai"), base_url=config.base_url("xai") or BASE_URL)
