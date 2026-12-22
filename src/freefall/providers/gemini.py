"""Google Gemini `streamGenerateContent` (SSE) over httpx."""

from __future__ import annotations

import re
from typing import AsyncIterator, Sequence

from ..redact import redact_provider_text
from ._http import sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec


_GENERATION_4_NAMES = ("helium", "hydrogen", "neon", "argon", "carbon")
_HARD_BLOCK_REASONS = frozenset({"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"})
_HIGHER_THINKING = frozenset({"medium", "high", "xhigh"})


def _model_version(model: str) -> tuple[int, int]:
    m = re.search(r"gemini-(\d+)(?:\.(\d+))?", model)
    if m:
        return int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 0
    low = model.lower()
    if any(name in low for name in _GENERATION_4_NAMES):
        return 4, 0
    return 2, 0


def _supports_temperature(model: str) -> bool:
    major, minor = _model_version(model)
    return not (major >= 4 or (major == 3 and minor >= 6))


def _accumulate_usage(dst: StreamTiming, prev: StreamTiming) -> None:
    for field in ("input_tokens", "output_tokens"):
        a = getattr(prev, field, None)
        b = getattr(dst, field, None)
        if a is not None or b is not None:
            setattr(dst, field, (a or 0) + (b or 0))


def default_thinking(model: str) -> dict | None:
    """Lowest-latency thinking setting for a control loop.

    Gemini 2.x Flash takes `thinkingBudget: 0`; Gemini 3.x Flash (except 3.8)
    uses `thinkingLevel: minimal`; Gemini 4 models and `gemini-3.8-flash`
    reject `minimal` and support `low` as their lowest level. Gemini 2/3 Pro
    models keep defaults.
    """
    major, minor = _model_version(model)
    if major >= 4:
        if any(tag in model for tag in ("live", "image", "tts", "embedding", "decision")):
            return None
        return {"thinkingLevel": "low"}
    if "flash" not in model:
        return None
    if major < 3:
        return {"thinkingBudget": 0}
    if major == 3 and minor >= 8:
        return {"thinkingLevel": "low"}
    return {"thinkingLevel": "minimal"}


# Gemini counts thinking tokens against maxOutputTokens: gemini-4-hydrogen at
# thinkingLevel low spent 53 to 183 of them on one planner turn, and with a
# budget below that it returned no text (finishReason MAX_TOKENS). A model
# that may think gets this much room on top of the turn's own max_tokens;
# unused room costs nothing.
THINKING_HEADROOM = 2048
# The lowest output cap among current models (gemini-4-argon and -carbon).
MAX_OUTPUT_CAP = 32768


def output_budget(max_tokens: int, thinking: dict | None) -> int:
    """maxOutputTokens for a turn of `max_tokens` visible tokens. No headroom
    when thinking is off (thinkingBudget 0) or minimal; otherwise the model
    may think, at the level asked or at its own default."""
    if thinking and (thinking.get("thinkingBudget") == 0 or thinking.get("thinkingLevel") == "minimal"):
        return max_tokens
    return max(max_tokens, min(max_tokens + THINKING_HEADROOM, MAX_OUTPUT_CAP))


def build_payload(
    messages: list[Message],
    images: Sequence[Frame],
    max_tokens: int,
    thinking: dict | None,
    *,
    model: str = "",
) -> dict:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    contents: list[dict] = []
    for m in messages:
        if m.role == "system":
            continue
        role = "model" if m.role == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m.content}]})
    if images:
        if not contents or contents[-1]["role"] != "user":
            contents.append({"role": "user", "parts": []})
        parts = [{"inline_data": {"mime_type": f.mime, "data": f.b64()}} for f in images]
        contents[-1]["parts"] = parts + contents[-1]["parts"]
    gen: dict = {"maxOutputTokens": output_budget(max_tokens, thinking)}
    if not model or _supports_temperature(model):
        gen["temperature"] = 0.2
    if thinking:
        gen["thinkingConfig"] = dict(thinking)
    payload: dict = {"contents": contents, "generationConfig": gen}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    return payload


def _drop_thinking_for_retry(payload: dict, exc: ProviderError) -> bool:
    """Retry a bad request once, reusing the frames encoded for this turn."""
    # Only the prefix comes from the HTTP status. The error body or an SSE
    # error on a successful response can also mention "HTTP 400".
    if not str(exc).startswith("HTTP 400 from "):
        return False
    return payload["generationConfig"].pop("thinkingConfig", None) is not None


class GeminiProvider:
    supports_images = True
    supports_audio_in = True  # via inline audio parts; the MVP streams text only
    # Gemini writes points on a 0-1000 grid whatever the prompt asks; the brain
    # converts them to the frame's pixels (commands.grid_to_frame).
    coordinate_space = "norm1000"

    def __init__(self, model: str, api_key: str | None, base_url: str, thinking: dict | None | str = "auto"):
        self.model = model.removeprefix("models/")
        self.name = f"gemini:{self.model}"
        self._key = api_key
        self.base_url = base_url
        # Flash models think by default; for a control loop latency matters more.
        self.thinking = default_thinking(self.model) if thinking == "auto" else thinking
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
            raise ProviderError("no Gemini API key (set GEMINI_API_KEY)")
        url = f"{self.base_url}/models/{self.model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self._key, "content-type": "application/json"}
        self.timing = StreamTiming()
        payload = build_payload(messages, images, max_tokens, self.thinking, model=self.model)
        retried = False
        empty_retried = False
        prior_timing: StreamTiming | None = None
        while True:
            yielded = False
            finish_reasons: list[str] = []
            block_reason: str | None = None
            thought_tokens = 0
            try:
                async for ev in sse_json(
                    url,
                    headers=headers,
                    payload=payload,
                    timing=self.timing,
                    base_url=self.base_url,
                    model_spec=self.name,
                ):
                    if "error" in ev:
                        err = ev["error"] if isinstance(ev["error"], dict) else {}
                        status = err.get("status", "unknown")
                        detail = redact_provider_text(str(err.get("message") or ""))[:200]
                        raise ProviderError(f"Gemini error: {status}" + (f": {detail}" if detail else ""))
                    pf = ev.get("promptFeedback")
                    if isinstance(pf, dict) and pf.get("blockReason"):
                        block_reason = str(pf["blockReason"])
                    for cand in ev.get("candidates", []):
                        for part in cand.get("content", {}).get("parts", []):
                            text = part.get("text")
                            if text and not part.get("thought"):
                                self.timing.mark_token()
                                # Any output rules out retrying the first request.
                                # Only a nonblank reply confirms the fallback.
                                if not yielded:
                                    yielded = not retried or not text.isspace()
                                yield text
                        fr = cand.get("finishReason")
                        if isinstance(fr, str) and fr:
                            finish_reasons.append(fr)
                            if fr == "MAX_TOKENS":
                                self.timing.truncated = True
                    usage = ev.get("usageMetadata")
                    if usage:
                        self.timing.input_tokens = usage.get("promptTokenCount")
                        self.timing.output_tokens = usage.get("candidatesTokenCount")
                        if isinstance(usage.get("thoughtsTokenCount"), int):
                            thought_tokens = usage["thoughtsTokenCount"]
            except ProviderError as exc:
                if not yielded and _drop_thinking_for_retry(payload, exc):
                    retried = True
                    self.timing = StreamTiming()
                    continue
                if prior_timing is not None:
                    _accumulate_usage(self.timing, prior_timing)
                raise
            if not yielded and not retried:
                reason = finish_reasons[-1] if finish_reasons else "NONE"
                cands = self.timing.output_tokens or 0
                hard_block = bool(block_reason) or reason in _HARD_BLOCK_REASONS
                if not empty_retried and not hard_block:
                    empty_retried = True
                    tc = payload.get("generationConfig", {}).get("thinkingConfig")
                    if isinstance(tc, dict) and tc.get("thinkingLevel") in _HIGHER_THINKING:
                        tc["thinkingLevel"] = "low"
                    prior_timing = self.timing
                    self.timing = StreamTiming()
                    continue
                if prior_timing is not None:
                    _accumulate_usage(self.timing, prior_timing)
                self.timing.mark_done()
                if block_reason:
                    raise ProviderError(f"Gemini blocked the request ({block_reason})")
                raise ProviderError(
                    f"Gemini returned no text (finishReason={reason}, thoughts={thought_tokens}, candidates={cands})"
                )
            if prior_timing is not None:
                _accumulate_usage(self.timing, prior_timing)
            if retried and yielded:
                self.thinking = None
            self.timing.mark_done()
            return


def create(model: str, config) -> GeminiProvider:
    return GeminiProvider(model, config.api_key("gemini"), config.base_url("gemini"))
