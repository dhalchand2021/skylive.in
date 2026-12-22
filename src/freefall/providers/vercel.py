"""Vercel AI Gateway: one key (AI_GATEWAY_API_KEY), models from many labs.

Spec `vercel:<provider/model>`, e.g. `vercel:google/gemini-3.1-flash-lite`.
The gateway speaks OpenAI Chat Completions at https://ai-gateway.vercel.sh/v1,
so frames travel as `image_url` parts. There is no default model yet: the
spec must name one (`freefall models --provider vercel --vision --tools` lists the
models that take images and call tools).

Freefall drives models with command lines (the brain grammar). When the brain passes
tools, they are sent as OpenAI function tools, and a streamed tool call comes
back as one command line (`click 120 340`), so it goes through the same parser
and safety gate as text.
"""

from __future__ import annotations

import json
from typing import Any, AsyncIterator, Sequence

from ..commands import quote
from ..redact import redact_provider_text
from ._http import sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from .openai_compatible import OpenAICompatibleProvider

BASE_URL = "https://ai-gateway.vercel.sh/v1"
KEY_ENV = "AI_GATEWAY_API_KEY"
# Tool arguments that already hold a whole command line.
_LINE_ARGS = ("line", "command")


def _arg(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    return quote(str(value))


def tool_call_line(name: str, arguments: str, tools: Sequence[ToolSpec] = ()) -> str:
    """One command line for a function call: the verb, then its arguments in
    the order the tool declares them (numbers bare, text quoted)."""
    name = name.strip()
    try:
        args = json.loads(arguments) if arguments.strip() else {}
    except json.JSONDecodeError:
        args = {}
    if not isinstance(args, dict):
        args = {}
    for key in _LINE_ARGS:
        if isinstance(args.get(key), str) and len(args) == 1:
            return args[key].strip()
    spec = next((t for t in tools if t.name == name), None)
    order = list((spec.parameters.get("properties") or {}) if spec else ())
    order += [k for k in args if k not in order]
    parts = [name] + [_arg(args[k]) for k in order if k in args and args[k] is not None]
    return " ".join(parts)


def _error_text(err: Any) -> str:
    """What the gateway said, from the fields that carry it: an error event
    with only a code still names something instead of reading "vercel error:"."""
    if not isinstance(err, dict):
        return str(err)
    for key in ("message", "type", "code"):
        value = err.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
    return json.dumps(err, sort_keys=True) if err else "unknown error"


def _count(value: Any) -> int | None:
    """A token count, only when it is an integer. The run record adds these to
    ints, so a "12" or a 12.5 from the gateway would be stored as text."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _slot(tc: dict, default: int) -> int:
    """Which tool call a delta belongs to. A missing (or null) index takes the
    next slot; any other non-integer index is refused, because two calls merged
    into one slot build one command line out of both."""
    index = tc.get("index")
    if index is None:
        return default
    if not isinstance(index, int) or isinstance(index, bool):
        raise ProviderError(f"vercel sent an invalid tool call index: {index!r}")
    return index


def _check_tool_calls(tool_calls: Any) -> None:
    """Refuse a tool call list the stream cannot read before it is merged into
    one command line: entries are objects, the function is an object, and the
    name and arguments are text. Two calls merged into one slot build one
    command out of both, so a null index is dropped to take the next slot."""
    if tool_calls is None:
        return
    if not isinstance(tool_calls, list):
        raise ProviderError("vercel sent a tool call list that is not a list")
    for tc in tool_calls:
        if not isinstance(tc, dict):
            raise ProviderError("vercel sent a tool call that is not an object")
        _slot(tc, 0)
        if tc.get("index") is None and "index" in tc:
            del tc["index"]
        fn = tc.get("function")
        if fn is not None and not isinstance(fn, dict):
            raise ProviderError("vercel sent a tool call function that is not an object")
        fn = fn or {}
        name, arguments = fn.get("name"), fn.get("arguments")
        if name is not None and not isinstance(name, str):
            raise ProviderError("vercel sent a tool call name that is not text")
        if arguments is not None and not isinstance(arguments, str):
            raise ProviderError("vercel sent tool call arguments that are not text")


class VercelProvider(OpenAICompatibleProvider):
    vendor = "vercel"

    def headers(self) -> dict[str, str]:
        if not self._key:
            raise ProviderError(f"no Vercel AI Gateway key (set {KEY_ENV})")
        return super().headers()

    def request(
        self, messages: list[Message], images: Sequence[Frame], tools: Sequence[ToolSpec], max_tokens: int
    ) -> dict:
        p = self.payload(messages, images, max_tokens)
        if tools:
            p["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters or {"type": "object", "properties": {}},
                    },
                }
                for t in tools
            ]
            p["tool_choice"] = "auto"
        return p

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self.base_url:
            raise ProviderError("no base URL for vercel")
        self.timing = StreamTiming()
        calls: dict[int, dict[str, str]] = {}  # index -> {"name", "arguments"}
        async for ev in sse_json(
            f"{self.base_url}/chat/completions",
            headers=self.headers(),
            payload=self.request(messages, images, tools, max_tokens),
            timing=self.timing,
            base_url=self.base_url,
            model_spec=self.name,
        ):
            if "error" in ev:
                raise ProviderError(f"vercel error: {redact_provider_text(_error_text(ev['error']))[:200]}")
            choices = ev.get("choices")
            if choices is not None and not isinstance(choices, list):
                raise ProviderError("vercel sent a choices field that is not a list")
            for choice in choices or []:
                if not isinstance(choice, dict):
                    raise ProviderError("vercel sent a choice that is not an object")
                delta = choice.get("delta")
                if delta is not None and not isinstance(delta, dict):
                    raise ProviderError("vercel sent a delta that is not an object")
                delta = delta or {}
                text = delta.get("content")
                if text is not None and not isinstance(text, str):
                    raise ProviderError("vercel sent content that is not text")
                if text:
                    self.timing.mark_token()
                    yield text
                _check_tool_calls(delta.get("tool_calls"))
                for tc in delta.get("tool_calls") or []:
                    slot = calls.setdefault(int(tc.get("index", len(calls))), {"name": "", "arguments": ""})
                    fn = tc.get("function") or {}
                    slot["name"] += fn.get("name") or ""
                    slot["arguments"] += fn.get("arguments") or ""
                if choice.get("finish_reason") == "length":
                    self.timing.truncated = True
            usage = ev.get("usage")
            if isinstance(usage, dict):
                self.timing.input_tokens = _count(usage.get("prompt_tokens"))
                self.timing.output_tokens = _count(usage.get("completion_tokens"))
        for _, call in sorted(calls.items()):
            if call["name"]:
                self.timing.mark_token()
                yield "\n" + tool_call_line(call["name"], call["arguments"], tools) + "\n"
        self.timing.mark_done()


def create(model: str, config) -> VercelProvider:
    return VercelProvider(model, config.api_key("vercel"), config.base_url("vercel") or BASE_URL)
