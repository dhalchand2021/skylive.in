"""Anthropic Messages API (streaming SSE) over httpx."""

from __future__ import annotations

import time
from typing import AsyncIterator, Sequence

from ._http import sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

API_VERSION = "2023-06-01"
# [anthropic] fallbacks: when Claude's safety classifiers decline a step, the
# API runs it again on the model Anthropic recommends for that kind of
# refusal, on the same stream.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Fast mode has a rate limit of its own. After a 429 at fast speed that names
# no Retry-After, steps run at standard speed for this many seconds.
FAST_REST_S = 60.0


def build_payload(
    model: str,
    messages: list[Message],
    images: Sequence[Frame],
    max_tokens: int,
    *,
    fast: bool = False,
    effort: str = "",
    fallbacks: bool = False,
) -> dict:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    convo: list[dict] = []
    for m in messages:
        if m.role == "system":
            continue
        convo.append({"role": m.role, "content": [{"type": "text", "text": m.content}]})
    if images:
        if not convo or convo[-1]["role"] != "user":
            convo.append({"role": "user", "content": []})
        blocks = [
            {"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}} for f in images
        ]
        # Images before the text of the last user turn, as Anthropic recommends.
        convo[-1]["content"] = blocks + convo[-1]["content"]
    payload = {"model": model, "max_tokens": max_tokens, "messages": convo, "stream": True}
    if system:
        payload["system"] = system
    # [anthropic] fast in the config: faster output at a higher price, only on
    # the models that offer it (the API refuses the others).
    if fast:
        payload["speed"] = "fast"
    # [anthropic] effort: how much the model thinks before it answers. Every
    # step of a task waits for that thinking, which also counts against max_tokens.
    if effort:
        payload["output_config"] = {"effort": effort}
    if fallbacks:
        payload["fallbacks"] = "default"
    return payload


def refusal_text(ev: dict) -> str:
    """The error for a step that Claude's safety classifiers declined."""
    delta = ev.get("delta") if isinstance(ev.get("delta"), dict) else {}
    details = delta.get("stop_details") or ev.get("stop_details")
    details = details if isinstance(details, dict) else {}
    text = f"Claude declined this step (refusal, category {details.get('category') or 'none'})"
    explanation = details.get("explanation")
    if isinstance(explanation, str) and explanation:
        text += f": {explanation[:200]}"
    return text


class AnthropicProvider:
    supports_images = True
    supports_audio_in = False

    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        *,
        fast: bool = False,
        effort: str = "",
        fallbacks: bool = False,
    ):
        self.model = model
        self.name = f"anthropic:{model}"
        self._key = api_key
        self.base_url = base_url
        self.fast = fast
        self.effort = effort
        self.fallbacks = fallbacks
        # Steps run at standard speed until this time.monotonic() value after
        # fast mode's own rate limit was reached.
        self._fast_rest_until = 0.0
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self._key:
            raise ProviderError("no Anthropic API key (set ANTHROPIC_API_KEY)")
        start = time.monotonic()
        fast = self.fast and start >= self._fast_rest_until
        try:
            async for text in self._stream(messages, images, max_tokens, fast=fast, start=start):
                yield text
        except ProviderError as e:
            # Fast mode's own rate limit, reached before any text came: this
            # step runs at standard speed, and so do the next ones until the
            # limit's Retry-After has passed. Time to first token counts from
            # the first attempt.
            if not (fast and e.status == 429 and self.timing.first_token_at is None):
                raise
            self._fast_rest_until = time.monotonic() + (e.retry_after or FAST_REST_S)
            async for text in self._stream(messages, images, max_tokens, fast=False, start=start):
                yield text

    def _speed(self, usage: object) -> None:
        """The speed this reply runs at ("fast" or "standard"), from the first
        usage object that says."""
        if self.timing.speed is None and isinstance(usage, dict) and isinstance(usage.get("speed"), str):
            self.timing.speed = usage["speed"]

    async def _stream(
        self,
        messages: list[Message],
        images: Sequence[Frame],
        max_tokens: int,
        *,
        fast: bool,
        start: float,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming(request_start=start)
        headers = {"x-api-key": self._key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        if self.fallbacks:
            headers["anthropic-beta"] = FALLBACK_BETA
        payload = build_payload(
            self.model,
            messages,
            images,
            max_tokens,
            fast=fast,
            effort=self.effort,
            fallbacks=self.fallbacks,
        )
        async for ev in sse_json(
            f"{self.base_url}/messages",
            headers=headers,
            payload=payload,
            timing=self.timing,
            base_url=self.base_url,
            model_spec=self.name,
        ):
            kind = ev.get("type")
            if kind == "content_block_delta":
                delta = ev.get("delta")
                if not isinstance(delta, dict):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if delta.get("type") != "text_delta":
                    continue
                text = delta.get("text")
                if not isinstance(text, str):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if text:
                    self.timing.mark_token()
                    yield text
            elif kind == "message_start":
                usage = ev.get("message", {}).get("usage", {})
                self.timing.input_tokens = usage.get("input_tokens")
                self._speed(usage)
            elif kind == "message_delta":
                usage = ev.get("usage", {})
                self.timing.output_tokens = usage.get("output_tokens")
                self._speed(usage)
                reason = (ev.get("delta") or {}).get("stop_reason")
                if reason == "max_tokens":
                    self.timing.truncated = True
                elif reason == "refusal":
                    # The finished lines have already run. The rest of the
                    # reply is incomplete, so none of it runs.
                    raise ProviderError(refusal_text(ev))
            elif kind == "error":
                raise ProviderError(f"Anthropic error: {ev.get('error', {}).get('type', 'unknown')}")
            elif kind == "message_stop":
                self.timing.mark_done()
                return
        raise ProviderError("Anthropic stream ended before message_stop")


def create(model: str, config) -> AnthropicProvider:
    return AnthropicProvider(
        model,
        config.api_key("anthropic"),
        config.base_url("anthropic"),
        fast=config.anthropic_fast(model),
        effort=config.anthropic_effort(model),
        fallbacks=config.anthropic_fallbacks(model),
    )
