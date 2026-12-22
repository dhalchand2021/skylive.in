"""OpenCode Go decision models: Jev, Gemini Decision and GPT-6 Luna Decision.

Go serves them in OpenAI's Decisions format at
`https://opencode.ai/inference/go/openai/v1/decisions` with the same personal
API key as the planner (`opencode-go:<model>`). Decision models answer typed
questions about a state; they do not write command lines. Decision requests do
not need Go's `x-opencode-session` header.

Specs: `opencode-go:jev-1.14` (or `opencode-go:jev`),
`opencode-go:gemini-decision-1`, `opencode-go:gpt-6-luna-decision`;
`opencode-go:` with no model uses `jev-1.14`.
"""

from __future__ import annotations

from time import perf_counter

import httpx

from .. import __version__
from ..providers._http import _safe_error_text, client
from ..providers.base import ProviderError
from ..providers.openai_responses import image_part
from .openai_decisions import question
from .structured import answers, validate

DEFAULT_MODEL = "jev-1.14"
ALIASES = {"jev": "jev-1.14"}


class OpenCodeGoDecisions:
    def __init__(self, model: str = "", *, api_key: str | None = None, base_url: str = ""):
        self.model = ALIASES.get(model, model) or DEFAULT_MODEL
        self.name = f"opencode-go:{self.model}"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def decide(self, questions, *, text="", images=(), state=None):
        if not questions:
            return []
        validate(questions)
        if not self.api_key:
            raise ProviderError("no OpenCode Go API key (set OPENCODE_API_KEY)")
        if not self.base_url:
            raise ProviderError("no base URL for opencode-go")
        start = perf_counter()
        parts = [{"type": "input_text", "text": text}] if text else []
        if state is not None:
            parts.append({"type": "input_json", "data": state})
        parts.extend(image_part(frame) for frame in images)
        body = {
            "model": self.model,
            "input": [{"role": "user", "content": parts}],
            "questions": [question(q) for q in questions],
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "user-agent": f"freefall/{__version__}",
        }
        response = await client(self.base_url).post(
            f"{self.base_url}/decisions",
            json=body,
            headers=headers,
            timeout=httpx.Timeout(30.0, connect=10.0),
        )
        if response.status_code >= 400:
            raise ProviderError(
                f"HTTP {response.status_code} from {httpx.URL(self.base_url).host}: "
                f"{_safe_error_text(response.content)}"
            )
        try:
            data = response.json()
        except ValueError:
            raise ProviderError(f"{self.name}: decisions reply is not JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get("answers"), list):
            raise ProviderError(f"{self.name}: decisions reply has no answers list")
        try:
            return answers(questions, data["answers"], self.name, start)
        except (ValueError, TypeError) as exc:
            raise ProviderError(f"{self.name}: invalid decisions reply ({exc})") from None


def create(model: str, config) -> OpenCodeGoDecisions:
    return OpenCodeGoDecisions(
        model,
        api_key=config.api_key("opencode-go"),
        base_url=config.base_url("opencode-go"),
    )
