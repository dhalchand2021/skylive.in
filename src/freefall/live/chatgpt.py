"""ChatGPT plan Live backend: Codex realtime v3 over WebRTC (public #932).

With a ChatGPT sign-in, `codex app-server` starts a realtime session only as
`version: "v3"` over WebRTC; the WebSocket transport still asks for an API
key. The client makes the SDP offer and carries audio and the `oai-events`
data channel; Codex only signals (`thread/realtime/start` -> `thread/realtime/sdp`).

v3 is voice only. It takes no images (`max_fps = 0`) and no function tools
(the server rejects `session.tools`). Its one way to act is a delegation: the
model hands the user's request to the client as text (`delegation.created`).
We report that as the `task` tool with `op: delegate`, so the planner does
the screen work, and send the result back with `delegation.context.append`.

Media go through a `CallTransport` so the backend is testable without a
network. On macOS the default transport is `WebKitCallTransport`, which
drives a hidden WKWebView helper process (see live/webkit.py).
"""

from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol, Sequence

from ..providers.base import ProviderError
from ..types import Frame, ToolSpec
from .base import LiveEvent, Usage

# Codex splits context appends at 500 bytes; the server rejects longer ones.
CONTEXT_APPEND_MAX_BYTES = 500
SDP_TIMEOUT_S = 20.0
DELEGATE_TOOL = "task"

VOICE_PROMPT = (
    "You are the voice of Freefall, which acts on the user's Mac. You cannot see the screen. "
    "Whenever the user wants something done or looked at on the computer, delegate it with the "
    "request in the user's own words, say one short sentence that you are on it, and read the "
    "result to the user when it comes back. Keep every reply short."
)


class CallTransport(Protocol):
    """One WebRTC call: an audio track each way and the `oai-events` data channel."""

    out_rate: int  # PCM16 mono rate of the audio this transport yields
    owns_client_audio: bool  # transport captures mic and plays audio itself

    async def offer(self) -> str: ...
    async def answer(self, sdp: str) -> None: ...
    async def send_audio(self, pcm: bytes, rate: int) -> None: ...
    async def send_event(self, event: dict) -> None: ...
    def incoming(self) -> AsyncIterator[tuple[str, Any]]:
        """Yields ("event", dict) for data channel messages and ("audio", bytes) for PCM16."""
        ...

    async def close(self) -> None: ...


def chunks(text: str, limit: int = CONTEXT_APPEND_MAX_BYTES) -> list[str]:
    """Split at character boundaries into pieces of at most `limit` UTF-8 bytes."""
    out: list[str] = []
    cur, size = [], 0
    for ch in text:
        n = len(ch.encode())
        if size + n > limit and cur:
            out.append("".join(cur))
            cur, size = [], 0
        cur.append(ch)
        size += n
    if cur:
        out.append("".join(cur))
    return out


def result_text(result: dict) -> str:
    """What the voice model hears back for a delegation."""
    if result.get("ok") is False:
        return f"Freefall could not start it: {result.get('error') or 'unknown error'}"
    note = result.get("note") or "Freefall started it."
    return str(note)


def usage_from(u: dict[str, Any]) -> Usage:
    i = u.get("input_token_details") or {}
    o = u.get("output_token_details") or {}
    return Usage(
        in_text=int(i.get("text_tokens") or 0),
        in_audio=int(i.get("audio_tokens") or 0),
        out_text=int(o.get("text_tokens") or 0),
        out_audio=int(o.get("audio_tokens") or 0),
    )


def map_event(ev: dict) -> LiveEvent | None:
    """One v3 data channel event as a LiveEvent (None for events we skip)."""
    kind = ev.get("type")
    if kind == "input_transcript.added":
        return LiveEvent("transcript_in", text=str((ev.get("item") or {}).get("text") or ""))
    if kind == "output_transcript.added":
        return LiveEvent("transcript_out", text=str((ev.get("item") or {}).get("text") or ""))
    if kind == "turn.done":
        turn = ev.get("turn") or {}
        if turn.get("role") == "user":
            return LiveEvent("transcript_in", text=str(turn.get("transcript") or "").strip(), final=True)
        if turn.get("role") == "assistant":
            return LiveEvent("turn_complete")
        return None
    if kind == "delegation.created":
        item = ev.get("item") or {}
        if item.get("type") != "delegation" or item.get("target") != "client" or not item.get("id"):
            return None
        text = "".join(
            str(c.get("text") or "") for c in item.get("content") or () if c.get("type") == "input_text"
        ).strip()
        return LiveEvent(
            "tool_call", call_id=str(item["id"]), name=DELEGATE_TOOL, args={"op": "delegate", "text": text}
        )
    if kind == "session.usage.updated":
        u = ev.get("usage") if isinstance(ev.get("usage"), dict) else ev
        return LiveEvent("usage", usage=usage_from(u))
    if kind == "error":
        err = ev.get("error") or {}
        return LiveEvent("error", text=str(err.get("message") or "realtime error")[:300])
    return None


class ChatGPTLiveBackend:
    max_fps = 0.0  # v3 takes no images
    prefers_crops = False
    audio_rate = 24_000
    # LiveAgent offers only the task tool and sends no screen frames.
    delegates_only = True

    def __init__(
        self,
        model: str = "",
        *,
        transport: CallTransport | None,
        client: Callable[[], Awaitable[Any]],
        prompt: str = VOICE_PROMPT,
        sdp_timeout_s: float = SDP_TIMEOUT_S,
    ):
        self.model = "" if model in ("", "default") else model
        self.name = f"chatgpt-live:{self.model or 'default'}"
        self._transport = transport
        self._client_factory = client
        self.prompt = prompt
        self.sdp_timeout_s = sdp_timeout_s
        self._client: Any = None
        self.thread_id: str | None = None
        self._notes: asyncio.Queue | None = None
        self.q: asyncio.Queue[LiveEvent] = asyncio.Queue()
        self._pumps: list[asyncio.Task] = []
        self._closed = False
        self.frames_sent = 0
        self.reconnects = 0

    @property
    def transport(self) -> CallTransport:
        if self._transport is None:
            raise ProviderError("ChatGPT Live needs a WebRTC transport, and this build has none yet")
        return self._transport

    @property
    def owns_client_audio(self) -> bool:
        return getattr(self._transport, "owns_client_audio", False) is True

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        # `system` and `tools` describe screen tools v3 cannot use; the voice
        # model gets its own prompt and delegates instead.
        transport = self.transport
        self._client = await self._client_factory()
        started = await self._client.request(
            "thread/start", {"ephemeral": True, "sandbox": "read-only", "approvalPolicy": "never"}
        )
        self.thread_id = str(((started or {}).get("thread") or {}).get("id") or "")
        if not self.thread_id:
            raise ProviderError("Codex started no thread for ChatGPT Live")
        self._notes = self._client.subscribe(self.thread_id)
        offer = await transport.offer()
        params: dict[str, Any] = {
            "threadId": self.thread_id,
            "version": "v3",
            "outputModality": "audio",
            "includeStartupContext": False,
            "clientManagedHandoffs": True,
            "prompt": self.prompt,
            "transport": {"type": "webrtc", "sdp": offer},
        }
        if self.model:
            params["model"] = self.model
        await self._client.request("thread/realtime/start", params)
        await transport.answer(await self._wait_sdp())
        self._pumps = [asyncio.create_task(self._pump_codex()), asyncio.create_task(self._pump_call())]

    async def _wait_sdp(self) -> str:
        assert self._notes is not None
        try:
            async with asyncio.timeout(self.sdp_timeout_s):
                while True:
                    msg = await self._notes.get()
                    if msg is None:
                        raise ProviderError("the Codex CLI stopped before ChatGPT Live connected")
                    method, p = msg.get("method"), msg.get("params") or {}
                    if method == "thread/realtime/sdp" and p.get("sdp"):
                        return str(p["sdp"])
                    if method == "thread/realtime/error":
                        raise ProviderError(f"ChatGPT Live: {p.get('message') or 'realtime error'}")
                    if method == "thread/realtime/closed":
                        raise ProviderError("ChatGPT Live closed before it connected")
        except TimeoutError as exc:
            raise ProviderError(f"Codex sent no WebRTC answer in {self.sdp_timeout_s:.0f} s") from exc

    async def _pump_codex(self) -> None:
        assert self._notes is not None
        while True:
            msg = await self._notes.get()
            if msg is None:
                await self.q.put(LiveEvent("error", text="the Codex CLI stopped"))
                await self.q.put(LiveEvent("closed"))
                return
            method, p = msg.get("method"), msg.get("params") or {}
            if method == "thread/realtime/error":
                await self.q.put(LiveEvent("error", text=str(p.get("message") or "realtime error")[:300]))
            elif method == "thread/realtime/closed":
                await self.q.put(LiveEvent("closed"))
                return

    async def _pump_call(self) -> None:
        async for kind, payload in self.transport.incoming():
            if kind == "audio":
                from .base import resample_pcm16

                pcm = resample_pcm16(payload, self.transport.out_rate, self.audio_rate)
                await self.q.put(LiveEvent("audio_out", audio=pcm))
            elif kind == "event" and isinstance(payload, dict):
                ev = map_event(payload)
                if ev is not None:
                    await self.q.put(ev)

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        await self.transport.send_audio(pcm, rate)

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        return False

    async def send_text(self, text: str) -> None:
        for part in chunks(text):
            await self.transport.send_event(
                {"type": "session.context.append", "content": [{"type": "input_text", "text": part}]}
            )

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        if name != DELEGATE_TOOL or not call_id:
            return
        for part in chunks(result_text(result)):
            await self.transport.send_event(
                {
                    "type": "delegation.context.append",
                    "delegation_item_id": call_id,
                    "content": [{"type": "input_text", "text": part}],
                }
            )

    async def events(self) -> AsyncIterator[LiveEvent]:
        while True:
            ev = await self.q.get()
            yield ev
            if ev.kind == "closed":
                return

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for t in self._pumps:
            t.cancel()
        if self._client is not None and self.thread_id:
            try:
                await self._client.request("thread/realtime/stop", {"threadId": self.thread_id}, timeout=10)
            except ProviderError:
                pass
            self._client.unsubscribe(self.thread_id)
        if self._transport is not None:
            await self._transport.close()
        await self.q.put(LiveEvent("closed"))


def create(model: str, config, transport: CallTransport | None = None, **kw) -> ChatGPTLiveBackend:
    from ..providers import chatgpt as provider

    planner = provider.create("", config)
    kw.pop("speak", None)  # v3 always answers with audio; LiveAgent decides what plays
    kw.pop("silence_ms", None)  # server-side turn taking, nothing to tune
    if transport is None:
        from .webkit import webkit_transport

        transport = webkit_transport()
    return ChatGPTLiveBackend(model, transport=transport, client=planner._client, **kw)
