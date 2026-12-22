"""Mistral La Plateforme Chat Completions (OpenAI format), streamed.

One key (MISTRAL_API_KEY) for every Mistral model, e.g.
`mistral:mistral-5-flash` (the app's default) or
`mistral:mistral-small-latest`. Reasoning models stream their thinking as
content parts; the shared client keeps only the text parts."""

from __future__ import annotations

from collections.abc import Sequence

from .base import Frame, Message, ProviderError
from .openai_compatible import OpenAICompatibleProvider

# Mistral 5 Flash picked one of three reports itself when asked to send "the
# report". Not for the other models: with it, Mistral Medium asked about clear
# requests too.
ASK_WHICH = (
    "When a task sends, deletes, cancels, pays for or overwrites one thing and several on screen fit its "
    'description, do not pick one: reply only with say "...?" naming them. In every other case act at once, '
    "without asking."
)


class MistralProvider(OpenAICompatibleProvider):
    vendor = "mistral"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError("no Mistral API key (set MISTRAL_API_KEY)")
        return super().headers()

    @property
    def frame_size_in_prompt(self) -> bool:
        """Mistral 5 points on the 0-1000 grid. Next to the screenshot's size in
        pixels it often converts its grid coordinates again and misses."""
        return not self.model.startswith("mistral-5")

    @property
    def prompt_note(self) -> str:
        """A planner rule only this model needs."""
        return ASK_WHICH if self.model.startswith("mistral-5") else ""

    def payload(self, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
        p = super().payload(messages, images, max_tokens)
        if self.model.startswith("mistral-5"):
            # HTTP 400: "temperature is controlled by reasoning_effort for this model"
            del p["temperature"]
            p["reasoning_effort"] = "low"  # the default level thinks longer and clicks slightly worse
            # Its thinking counts against max_tokens: a turn could end on
            # "length" before the first command line.
            p["max_tokens"] += 1600
        return p


def create(model: str, config) -> MistralProvider:
    return MistralProvider(model, config.api_key("mistral"), config.base_url("mistral"))
