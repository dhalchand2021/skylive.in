"""OpenAI Realtime backend for the always-on session (gpt-realtime-2.1).

One persistent WebSocket with server VAD (manual turns for spoken replies), audio
in at 24 kHz, screen frames as still `input_image` conversation items, and
function calling. Realtime has no video input, so every frame is a separate
image item that stays in the context: we send changed regions when they are
small and delete old image items so the 128K context does not fill up.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import ssl
import time
from typing import Any, AsyncIterator, Sequence

import certifi
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from ..config import realtime_ws_url, ws_proxy
from ..providers.base import ProviderError
from ..types import Frame, ToolSpec
from .base import LiveEvent, Usage
from .turns import SpokenTurns


def usage_from(u: dict[str, Any]) -> Usage:
    i = u.get("input_token_details") or {}
    o = u.get("output_token_details") or {}
    out = Usage(
        in_text=int(i.get("text_tokens") or 0),
        in_audio=int(i.get("audio_tokens") or 0),
        in_image=int(i.get("image_tokens") or 0),
        out_text=int(o.get("text_tokens") or 0),
        out_audio=int(o.get("audio_tokens") or 0),
    )
    if not i and u.get("input_tokens"):
        out.in_text = int(u["input_tokens"])
    if not o and u.get("output_tokens"):
        out.out_text = int(u["output_tokens"])
    return out


class OpenAIRealtimeBackend:
    max_fps = 0.5  # every image is a separate item billed on each reply
    audio_rate = 24_000
    prefers_crops = True
    keep_images = 2
    vendor = "openai"
    function_call_event = "response.output_item.done"
    text_delta_events: tuple[str, ...] = ("response.output_text.delta", "response.output_audio_transcript.delta")
    audio_delta_events: tuple[str, ...] = ("response.output_audio.delta",)

    def __init__(
        self,
        model: str = "gpt-realtime-2.1",
        *,
        api_key: str | None,
        base_url: str = "https://api.openai.com/v1",
        silence_ms: int = 300,
        speak: bool = False,
        transcribe: str | None = "gpt-4o-mini-transcribe",
    ):
        if not api_key:
            raise ProviderError(f"no {self.vendor} API key")
        self.model = model
        self.name = f"{self.vendor}-realtime:{model}"
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.silence_ms = silence_ms
        self.speak = speak
        self.transcribe = transcribe
        self._ws = None
        self._cm = None
        self._lock = asyncio.Lock()
        self._images: list[str] = []
        self._crops_since_full = 0
        self._seq = 0
        self.frames_sent = 0
        self.reconnects = 0
        self._turns = SpokenTurns() if speak and self.vendor == "openai" else None
        self._response_active = False
        self._pending_response_create = False

    def url(self) -> str:
        return realtime_ws_url(self.base_url, self.model)

    def session_update(self, system: str, tools: Sequence[ToolSpec]) -> dict:
        audio_in: dict[str, Any] = {
            "format": {"type": "audio/pcm", "rate": 24000},
            "turn_detection": {
                "type": "server_vad",
                "silence_duration_ms": self.silence_ms,
                "create_response": True,
                "interrupt_response": True,
            },
        }
        if self.speak:
            audio_in["noise_reduction"] = {"type": "far_field"}
            # Keep speech detection, but only Freefall may start a spoken turn.
            audio_in["turn_detection"].update(
                threshold=0.6,
                silence_duration_ms=max(550, self.silence_ms),
                create_response=False,
                interrupt_response=False,
            )
        if self.transcribe:
            audio_in["transcription"] = {"model": self.transcribe}
        session: dict[str, Any] = {
            "type": "realtime",
            "instructions": system,
            "output_modalities": ["audio"] if self.speak else ["text"],
            "audio": {"input": audio_in},
            "tools": [
                {"type": "function", "name": t.name, "description": t.description, "parameters": t.parameters}
                for t in tools
            ],
            "tool_choice": "auto",
        }
        update = {"type": "session.update", "session": session}
        if self._turns is not None:
            update["event_id"] = "freefall_voice_setup"
        return update

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        url = self.url()
        ssl_ctx = ssl.create_default_context(cafile=certifi.where()) if url.lower().startswith("wss://") else None
        self._cm = connect(
            url,
            ssl=ssl_ctx,
            additional_headers={"Authorization": f"Bearer {self._key}"},
            max_size=16 << 20,
            proxy=ws_proxy(url),
        )
        self._ws = await self._cm.__aenter__()
        await self._send(self.session_update(system, tools))
        self._images.clear()
        self._crops_since_full = 0
        self.prefers_crops = False  # no full screen in the new conversation yet

    async def _send(self, payload: dict) -> None:
        if self._ws is None:
            raise ProviderError("Realtime WebSocket is not connected")
        async with self._lock:
            # Speech may have started while an image occupied the socket.
            if payload["type"] == "input_audio_buffer.append" and not self.accepts_mic():
                return
            await self._ws.send(json.dumps(payload))

    def accepts_mic(self) -> bool:
        return self._turns is None or self._turns.listening(time.monotonic())

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        from .base import resample_pcm16

        audio = resample_pcm16(pcm, rate, 24000)
        if self._turns is not None:
            if not self.accepts_mic():
                return
            if not self._turns.has_input and any(audio):
                self._turns.has_input = True
        await self._send({"type": "input_audio_buffer.append", "audio": base64.b64encode(audio).decode()})

    def image_content(self, frame: Frame) -> dict:
        return {"type": "input_image", "image_url": f"data:{frame.mime};base64,{frame.b64()}"}

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        crop = "crop" in frame.meta
        if crop and (not self._images or not self.prefers_crops):
            return False
        self._seq += 1
        item_id = f"img_{self._seq:06d}"
        content = [self.image_content(frame)]
        if note:
            content.insert(0, {"type": "input_text", "text": note})
        await self._send(
            {
                "type": "conversation.item.create",
                "item": {"id": item_id, "type": "message", "role": "user", "content": content},
            }
        )
        # Crops are relative to the previous update. Keep the whole chain
        # from its full screen, then replace it with a fresh full screen.
        rebase = self._crops_since_full > 0 and not crop
        while self._images and (rebase or len(self._images) >= self.keep_images):
            index = -1 if rebase else 0  # retire dependent crops before their base
            await self._send({"type": "conversation.item.delete", "item_id": self._images[index]})
            self._images.pop(index)
        self._images.append(item_id)
        self._crops_since_full = self._crops_since_full + 1 if crop else 0
        self.prefers_crops = self._crops_since_full + 1 < self.keep_images
        self.frames_sent += 1
        return True

    async def _respond(self) -> None:
        if self._turns is None:
            if self._response_active:
                self._pending_response_create = True
                return
            self._pending_response_create = False
            await self._send({"type": "response.create"})
            return
        request = {"type": "response.create"}
        self._turns.begin()
        self._seq += 1
        request["event_id"] = f"freefall_voice_turn_{self._seq}"
        await self._send(request)

    async def send_text(self, text: str) -> None:
        await self._send(
            {
                "type": "conversation.item.create",
                "item": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]},
            }
        )
        if self.accepts_mic():
            await self._respond()

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        await self._send(
            {
                "type": "conversation.item.create",
                "item": {"type": "function_call_output", "call_id": call_id, "output": json.dumps(result)},
            }
        )
        # A stopped tool must not start another spoken turn during teardown.
        cancelled = result.get("cancelled") is True
        if self._turns is None:
            if not cancelled:
                await self._respond()
        else:
            self._turns.tool_finished(call_id, cancelled)
            if self._turns.needs_continuation():
                await self._respond()

    async def events(self) -> AsyncIterator[LiveEvent]:
        cancelled_responses: dict[str, None] = {}
        while True:
            try:
                ev = json.loads(await self._ws.recv())
            except ConnectionClosed as exc:
                code = exc.rcvd.code if exc.rcvd is not None else None
                yield LiveEvent("error", text=f"closed ({code})")
                yield LiveEvent("closed")
                return
            kind = ev.get("type", "")
            turns = self._turns
            if turns is not None and kind == "session.updated":
                settings = ev.get("session", {}).get("audio", {}).get("input", {}).get("turn_detection") or {}
                if settings.get("create_response") is not False or settings.get("interrupt_response") is not False:
                    yield LiveEvent("error", text="OpenAI did not enable manual voice turns")
                    yield LiveEvent("closed")
                    return
            elif kind == "response.created":
                if turns is not None and not turns.responding:
                    yield LiveEvent("error", text="Unexpected automatic voice response")
                    yield LiveEvent("closed")
                    return
                self._response_active = True
            elif kind in self.text_delta_events or kind in self.audio_delta_events:
                response_id = ev.get("response_id")
                if isinstance(response_id, str) and response_id in cancelled_responses:
                    continue
                if kind in self.text_delta_events:
                    yield LiveEvent("transcript_out", text=ev.get("delta", ""))
                else:
                    try:
                        audio = base64.b64decode(ev.get("delta", ""))
                    except (binascii.Error, ValueError, TypeError):
                        continue
                    if turns is not None:
                        turns.playback(len(audio), time.monotonic())
                    yield LiveEvent("audio_out", audio=audio)
            elif kind == "conversation.item.input_audio_transcription.delta":
                yield LiveEvent("transcript_in", text=ev.get("delta", ""))
            elif kind == "conversation.item.input_audio_transcription.completed":
                yield LiveEvent("transcript_in", text=ev.get("transcript", ""), final=True)
            elif kind == "input_audio_buffer.speech_started":
                if turns is not None:
                    turns.speech_started(ev.get("item_id", ""), time.monotonic())
                yield LiveEvent("activity", active=True)
            elif kind == "input_audio_buffer.speech_stopped":
                yield LiveEvent("activity", active=False)
            elif kind == "input_audio_buffer.committed":
                if turns is not None and turns.accept(ev.get("item_id", ""), time.monotonic()):
                    await self._respond()
            elif kind == self.function_call_event:
                if kind == "response.output_item.done":
                    # The argument stream can end even when the call is interrupted.
                    ev = ev.get("item") or {}
                    if ev.get("type") != "function_call" or ev.get("status") != "completed":
                        continue
                try:
                    args = json.loads(ev.get("arguments") or "{}")
                except ValueError:
                    args = {"_raw": ev.get("arguments")}
                if turns is not None:
                    turns.tool_started(ev.get("call_id", ""))
                yield LiveEvent("tool_call", call_id=ev.get("call_id", ""), name=ev.get("name", ""), args=args)
            elif kind == "response.done":
                self._response_active = False
                resp = ev.get("response")
                if not isinstance(resp, dict):
                    resp = {}
                status = resp.get("status")
                if turns is not None:
                    turns.done(status if isinstance(status, str) else "", time.monotonic())
                    if turns.needs_continuation():
                        await self._respond()
                if not isinstance(status, str) or not status:
                    yield LiveEvent("error", text="Realtime response missing status")
                elif status == "cancelled":
                    response_id = resp.get("id")
                    if isinstance(response_id, str) and response_id:
                        cancelled_responses[response_id] = None
                        if len(cancelled_responses) > 256:
                            del cancelled_responses[next(iter(cancelled_responses))]
                    yield LiveEvent("interrupted")
                elif status in ("failed", "incomplete"):
                    # The session stays open. Report the outcome without the
                    # provider's free-form details, then finish this turn.
                    yield LiveEvent("error", text=f"Realtime response: {status}")
                if resp.get("usage"):
                    yield LiveEvent("usage", usage=usage_from(resp["usage"]))
                yield LiveEvent("turn_complete")
                if turns is None and self._pending_response_create:
                    self._pending_response_create = False
                    await self._send({"type": "response.create"})
            elif kind == "error":
                self._response_active = False
                err = ev.get("error") or {}
                yield LiveEvent("error", text=str(err.get("code") or err.get("message") or "error"))
                if turns is not None and str(err.get("event_id", "")).startswith("freefall_voice_"):
                    yield LiveEvent("closed")
                    return

    async def close(self) -> None:
        self._response_active = False
        self._pending_response_create = False
        if self._turns is not None:
            self._turns = SpokenTurns()
        cm, self._cm, self._ws = self._cm, None, None
        if cm is not None:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:
                pass


def create(model: str, config, **kw) -> OpenAIRealtimeBackend:
    return OpenAIRealtimeBackend(
        model or "gpt-realtime-2.1",
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
        **kw,
    )
