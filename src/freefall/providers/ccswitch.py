"""cc-switch: plan through the local proxy cc-switch already runs.

cc-switch (https://github.com/farion1231/cc-switch) keeps the API keys and the
provider list of Claude Code, Codex and friends, and runs one local proxy that
forwards each app's traffic to whichever provider is selected. Claude Code
points at it with `ANTHROPIC_BASE_URL`, Codex with `base_url` in
`~/.codex/config.toml`, and neither needs a key of its own: the proxy adds it.

This adapter uses that same proxy, so a machine already set up for Claude Code
or Codex needs no second key for Freefall:

    ccswitch:claude        the claude route: the model Claude Code uses now
    ccswitch:codex         the codex route: the model Codex uses now
    ccswitch:<model>       a model name, sent on the wire that name needs

A route name takes the model from that app's own configuration, which is what
"take over the proxy they already use" means: change the provider in cc-switch
and Freefall follows, with nothing to set here. `ccswitch:claude` reads
`ANTHROPIC_MODEL`, else `ANTHROPIC_DEFAULT_SONNET_MODEL`, from
`~/.claude/settings.json` (its `env` table, or the top level). `ccswitch:codex`
reads `model` from `~/.codex/config.toml`. Neither file is written, and no key
is read from either: only model names.

Which wire a model name goes to: `claude-*` and `anthropic/*` take Anthropic
Messages, everything else takes OpenAI Responses. `[ccswitch] wire` in the
config forces one. The proxy routes on the endpoint, so both live on one port.

Safety, because this is a local server the user runs:

- The address must be loopback (`127.0.0.1`, `localhost`, `::1`). A remote
  address is refused: this provider sends no key, so a remote one would be a
  server acting as the user's Claude Code or Codex account without any
  authentication, and Freefall would have no way to tell it from the real
  proxy. Use `openai-compatible:` with a key for a remote gateway.
- No key is ever read or sent. The proxy authenticates the request itself.
- The proxy's own `/health` is checked, and its answer is reported in plain
  words when the proxy is not running, so the user is not left with a bare
  connection error.

The proxy speaks SSE for both wires, so commands stream as they are written,
like every other provider.
"""

from __future__ import annotations

import base64
import json
import tomllib
from pathlib import Path
from typing import Any, AsyncIterator, Sequence
from urllib.parse import urlsplit

import httpx

from ..config import _is_loopback
from ..redact import redact_provider_text
from . import _http
from ._http import DEFAULT_TIMEOUT, _safe_error_text
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

# The port cc-switch's local proxy listens on (its own default).
DEFAULT_PORT = 15721
DEFAULT_BASE_URL = f"http://127.0.0.1:{DEFAULT_PORT}"

# The two wires the proxy offers. Both are plain paths under the proxy root:
# the proxy routes on the request shape, not on a prefix (its Claude Code and
# Codex routes share the port and are told apart by the endpoint).
WIRE_MESSAGES = "messages"
WIRE_RESPONSES = "responses"
WIRES = (WIRE_MESSAGES, WIRE_RESPONSES)

# Route names: take the model the app itself uses now, and the wire it speaks.
ROUTE_WIRES = {"claude": WIRE_MESSAGES, "codex": WIRE_RESPONSES}

# Model names that are Claude models: the Messages wire is what serves them.
_CLAUDE_PREFIXES = ("claude-", "claude/", "anthropic/", "anthropic.")

ANTHROPIC_VERSION = "2023-06-01"

PROXY_DOWN = (
    "cc-switch's local proxy is not answering at {url}. Start cc-switch (its local proxy is on by default: "
    "Settings > enable the local proxy) and try again."
)
REMOTE_REFUSED = (
    "ccswitch: only talks to a proxy on this Mac (127.0.0.1, localhost or ::1), not {host}. This provider sends "
    "no key: a remote address would be a server acting as your Claude Code or Codex account with no "
    "authentication. For a remote gateway use openai-compatible:<model> with a key."
)

# Models Claude Code and Codex use when their settings name none.
CLAUDE_FALLBACK = "claude-sonnet-5"
CODEX_FALLBACK = "gpt-6-luna"


def is_claude_model(model: str) -> bool:
    """True for a name that is a Claude model (what the Messages wire serves)."""
    return model.strip().lower().startswith(_CLAUDE_PREFIXES)


def check_loopback(base_url: str) -> None:
    """Refuse a proxy address that is not on this Mac (see the module docstring)."""
    try:
        host = urlsplit(base_url).hostname
    except ValueError:
        raise ProviderError("ccswitch: the proxy address is not a valid URL") from None
    if not _is_loopback(host):
        raise ProviderError(REMOTE_REFUSED.format(host=host or "(none)"))


# ------------------------------------------------------- the apps' own models
def claude_model(home: Path | None = None) -> str:
    """The model Claude Code sends to the proxy, from its own settings.

    `ANTHROPIC_MODEL` names the one it uses; otherwise the Sonnet alias does,
    since Claude Code picks a Sonnet model by default. Read only: the file is
    never written, and no key in it is read or used."""
    path = (home or Path.home()) / ".claude" / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return CLAUDE_FALLBACK
    if not isinstance(data, dict):
        return CLAUDE_FALLBACK
    # The `env` table is where cc-switch writes them; a hand-written file may
    # put them at the top level.
    for source in (data.get("env"), data):
        if not isinstance(source, dict):
            continue
        for name in ("ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL"):
            value = source.get(name)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return CLAUDE_FALLBACK


def codex_model(home: Path | None = None) -> str:
    """The model Codex sends to the proxy, from `~/.codex/config.toml`."""
    path = (home or Path.home()) / ".codex" / "config.toml"
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return CODEX_FALLBACK
    value = data.get("model") if isinstance(data, dict) else None
    return value.strip() if isinstance(value, str) and value.strip() else CODEX_FALLBACK


def route_model(route: str, home: Path | None = None) -> str:
    """The model a route name stands for: what that app uses now."""
    return claude_model(home) if route == "claude" else codex_model(home)


# ------------------------------------------------------------------- payloads
def _messages_payload(model: str, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
    """Anthropic Messages, the shape Claude Code sends to the proxy."""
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
    payload: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": convo, "stream": True}
    if system:
        payload["system"] = system
    return payload


def _responses_payload(model: str, messages: list[Message], images: Sequence[Frame], max_tokens: int) -> dict:
    """OpenAI Responses, the shape Codex sends to the proxy."""
    items = [{"role": m.role, "content": m.content} for m in messages]
    if images:
        if not items or items[-1]["role"] != "user":
            items.append({"role": "user", "content": ""})
        text = items[-1]["content"]
        parts = [{"type": "input_text", "text": text}] if text else []
        parts += [
            {
                "type": "input_image",
                "image_url": "data:" + f.mime + ";base64," + base64.b64encode(f.jpeg).decode("ascii"),
            }
            for f in images
        ]
        items[-1]["content"] = parts
    return {
        "model": model,
        "input": items,
        "stream": True,
        "store": False,
        "max_output_tokens": max_tokens,
    }


def _messages_text(event: dict) -> tuple[str, str]:
    """(kind, text) for one Messages SSE event.

    kind: "text", "done", "error", "meta", "". `meta` events carry usage and
    the stop reason (message_start, message_delta); the caller reads them
    with `_messages_meta` instead of dropping them."""
    kind = event.get("type")
    if kind == "content_block_delta":
        delta = event.get("delta")
        if not isinstance(delta, dict):
            return "error", "cc-switch sent an invalid content block delta"
        if delta.get("type") != "text_delta":
            return "", ""
        text = delta.get("text")
        if not isinstance(text, str):
            return "error", "cc-switch sent an invalid content block delta"
        return "text", text
    if kind == "message_start" or kind == "message_delta":
        return "meta", ""
    if kind == "message_stop":
        return "done", ""
    if kind == "error":
        err = event.get("error")
        msg = err.get("message") if isinstance(err, dict) else None
        return "error", str(msg or err or "unknown error")
    return "", ""


def _messages_meta(event: dict, timing: StreamTiming) -> None:
    """Usage and the stop reason, as the Anthropic adapter reads them.

    Without this a `max_tokens` stop leaves `truncated` false, so the brain
    would run a cut-off line such as `click 640 3`."""
    kind = event.get("type")
    if kind == "message_start":
        message = event.get("message")
        usage = (message.get("usage") if isinstance(message, dict) else None) or {}
        if isinstance(usage, dict):
            timing.input_tokens = usage.get("input_tokens")
        return
    if kind == "message_delta":
        usage = event.get("usage")
        if isinstance(usage, dict) and usage.get("output_tokens") is not None:
            timing.output_tokens = usage.get("output_tokens")
        delta = event.get("delta")
        if isinstance(delta, dict) and delta.get("stop_reason") == "max_tokens":
            timing.truncated = True


def _no_meta(event: dict, timing: StreamTiming) -> None:
    """The Responses wire carries its usage on `response.completed` instead."""


def _responses_text(event: dict) -> tuple[str, str]:
    """(kind, text) for one Responses SSE event. kind: "text", "done", "error", ""."""
    kind = event.get("type")
    if kind == "response.output_text.delta":
        text = event.get("delta")
        return ("text", text) if isinstance(text, str) else ("", "")
    if kind == "response.completed":
        return "done", ""
    if kind in ("error", "response.failed", "response.incomplete", "response.refusal.done"):
        err = event.get("error")
        if not isinstance(err, dict):
            response = event.get("response")
            err = (response.get("error") or response.get("incomplete_details")) if isinstance(response, dict) else None
        msg = None
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or err.get("type")
        return "error", str(msg or kind)
    return "", ""


class CCSwitchProvider:
    """Plans through the local proxy cc-switch runs, with no key of its own."""

    supports_images = True
    supports_audio_in = False

    def __init__(self, model: str, base_url: str, wire: str = "auto", name: str = ""):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.wire = wire if wire in WIRES else "auto"
        self.name = name or f"ccswitch:{model}"
        self.timing = StreamTiming()
        # The wire the last request actually used, once chosen.
        self.resolved_wire = "" if self.wire == "auto" else self.wire

    # ------------------------------------------------------------------ wire
    def wire_for(self) -> str:
        """Which wire this model's requests go to.

        A named wire wins. Otherwise the model's name decides: Claude models
        are what the Messages wire serves, everything else goes to Responses.
        The proxy's own model list is not consulted: it describes the models
        one route offers (Codex's catalog, with `slug` names), not which wire
        a given name needs, so asking it per turn bought nothing but a round
        trip. `wire` in the config forces either wire.
        """
        if self.wire in WIRES:
            return self.wire
        return WIRE_MESSAGES if is_claude_model(self.model) else WIRE_RESPONSES

    async def models(self) -> list[str]:
        """The proxy's model list (no key, nothing about the screen). [] on failure.

        The proxy answers Codex's own catalog shape (`models`, each entry's
        name in `slug`) on `/v1/models`; a plain OpenAI list (`data`, `id`) is
        read too, since a compatible proxy may serve either. A base URL off
        this Mac is refused before the request, like `stream` does: this
        adapter sends no key, so it never talks to another host."""
        try:
            check_loopback(self.base_url)
        except ProviderError:
            return []
        try:
            c = _http.client(self.base_url)
            resp = await c.get(f"{self.base_url}/v1/models", timeout=httpx.Timeout(5.0))
        except (httpx.HTTPError, OSError):
            return []
        if not resp.is_success:
            return []
        try:
            data = resp.json()
        except ValueError:
            return []
        if not isinstance(data, dict):
            return []
        entries = data.get("data")
        if not isinstance(entries, list):
            entries = data.get("models")
        out: list[str] = []
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            for key in ("id", "slug", "model"):
                value = entry.get(key)
                if isinstance(value, str) and value.strip():
                    out.append(value.strip())
                    break
        return out

    async def health(self) -> bool:
        """True when the proxy answers its own health check. False for a base
        URL off this Mac: this adapter never talks to another host."""
        try:
            check_loopback(self.base_url)
        except ProviderError:
            return False
        try:
            c = _http.client(self.base_url)
            resp = await c.get(f"{self.base_url}/health", timeout=httpx.Timeout(3.0))
        except (httpx.HTTPError, OSError):
            return False
        return resp.is_success

    async def check_ready(self) -> None:
        """Raise ProviderError in plain words when the proxy is not there.

        `stream` reports the same words when a request cannot connect; this is
        for a caller that wants to know before it starts (doctor, a bench)."""
        if not await self.health():
            raise ProviderError(PROXY_DOWN.format(url=self.base_url))

    # ---------------------------------------------------------------- stream
    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        check_loopback(self.base_url)
        self.timing = StreamTiming()
        wire = self.wire_for()
        self.resolved_wire = wire
        if wire == WIRE_MESSAGES:
            path, payload = "/v1/messages", _messages_payload(self.model, messages, images, max_tokens)
            headers = {"content-type": "application/json", "anthropic-version": ANTHROPIC_VERSION}
            read_event = _messages_text
            read_meta = _messages_meta
            done_marker = "message_stop"
        else:
            path, payload = "/v1/responses", _responses_payload(self.model, messages, images, max_tokens)
            headers = {"content-type": "application/json"}
            read_event = _responses_text
            read_meta = _no_meta
            done_marker = "response.completed"

        c = _http.client(self.base_url)
        try:
            async with c.stream(
                "POST", f"{self.base_url}{path}", headers=headers, json=payload, timeout=DEFAULT_TIMEOUT
            ) as resp:
                self.timing.mark_headers()
                if not resp.is_success:
                    body = await resp.aread()
                    reason = _safe_error_text(body, limit=300)
                    raise ProviderError(
                        f"HTTP {resp.status_code} from cc-switch's proxy" + (f": {reason}" if reason else ""),
                        status=resp.status_code,
                    )
                saw_event = False
                saw_text = False
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        event = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    saw_event = True
                    kind, text = read_event(event)
                    if kind == "text" and text:
                        saw_text = True
                        self.timing.mark_token()
                        yield text
                    elif kind == "meta":
                        read_meta(event, self.timing)
                    elif kind == "done":
                        self._usage(event, wire)
                        self.timing.mark_done()
                        return
                    elif kind == "error":
                        raise ProviderError(f"cc-switch's proxy: {redact_provider_text(text)[:200]}")
                if not saw_event:
                    kind = resp.headers.get("content-type", "").split(";")[0] or "no content type"
                    raise ProviderError(f"cc-switch's proxy sent no stream events (reply type {kind})")
                # Text alone does not mean the reply is complete: the stream can
                # close cleanly after a partial line, and the brain then flushes
                # the parser and may run a cut-off command (`click 640 3`). Only
                # the wire's own completion marker makes a turn safe to accept,
                # as the Anthropic adapter requires.
                raise ProviderError(
                    f"cc-switch's proxy ended the stream before {done_marker}"
                    + (" (some text had arrived, but the reply was cut off)" if saw_text else "")
                )
        except httpx.TimeoutException as exc:
            raise ProviderError(f"cc-switch's proxy timed out ({exc.__class__.__name__})") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                f"could not reach cc-switch's proxy at {self.base_url} ({exc.__class__.__name__})"
                + ("" if await self.health() else ". " + PROXY_DOWN.format(url=self.base_url))
            ) from exc

    def _usage(self, event: dict, wire: str) -> None:
        if wire == WIRE_RESPONSES:
            usage = (event.get("response") or {}).get("usage") or {}
            self.timing.input_tokens = usage.get("input_tokens")
            self.timing.output_tokens = usage.get("output_tokens")
            return
        usage = event.get("usage") or {}
        self.timing.output_tokens = usage.get("output_tokens") or self.timing.output_tokens


def create(model: str, config: Any) -> CCSwitchProvider:
    """`ccswitch:<model>`, `ccswitch:claude` or `ccswitch:codex`.

    A route name (`claude`, `codex`) becomes the model that app uses now, on
    that app's wire. Any other name is a model, on the wire its name needs or
    the one `[ccswitch] wire` names.
    """
    base_url = config.base_url("ccswitch") or DEFAULT_BASE_URL
    wire = getattr(config, "ccswitch_wire", "auto") or "auto"
    chosen = (model or "claude").strip()
    route = chosen.lower()
    if route in ROUTE_WIRES:
        return CCSwitchProvider(
            route_model(route),
            base_url,
            wire=ROUTE_WIRES[route],
            name=f"ccswitch:{route}",
        )
    return CCSwitchProvider(chosen, base_url, wire=wire, name=f"ccswitch:{chosen}")
