"""One explicit turn per WebSocket. Audio chunks are raw mono PCM16LE at 24 kHz."""

import asyncio
import base64
import json
import os
import ssl
from dataclasses import asdict
from urllib.parse import urlencode

import certifi
from websockets.asyncio.client import connect

from ..config import ws_proxy
from .base import ProviderError, StreamTiming
from .openai_responses import image_part


class OpenAIRealtime:
    supports_images = True
    supports_audio_in = True

    def __init__(
        self,
        model="gpt-realtime-2.1",
        *,
        api_key=None,
        base_url="https://api.openai.com/v1",
    ):
        self.model = model
        self.name = f"openai-realtime:{model}"
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800, audio=None):
        """Supply a finite async iterable of PCM chunks via audio to stream an utterance."""
        self.timing = StreamTiming()
        key = self.api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ProviderError("no OpenAI API key (set OPENAI_API_KEY)")
        if self.base_url.startswith("https://"):
            websocket_base = "wss://" + self.base_url[len("https://"):]
        elif self.base_url.startswith("http://"):
            websocket_base = "ws://" + self.base_url[len("http://"):]
        else:
            raise ProviderError("OpenAI Realtime base URL must use HTTP or HTTPS")
        url = (
            websocket_base
            + "/realtime?"
            + urlencode({"model": self.model})
        )
        ssl_context = (
            ssl.create_default_context(cafile=certifi.where())
            if websocket_base.startswith("wss://")
            else None
        )
        async with connect(
            url,
            ssl=ssl_context,
            additional_headers={"Authorization": f"Bearer {key}"},
            proxy=ws_proxy(url),
        ) as ws:
            self.timing.mark_headers()

            async def send(kind, **fields):
                await ws.send(json.dumps({"type": kind, **fields}))

            session = {
                "type": "realtime",
                "output_modalities": ["text"],
                "max_output_tokens": max_tokens,
                "audio": {
                    "input": {
                        "turn_detection": None,
                        "format": {"type": "audio/pcm", "rate": 24000},
                    }
                },
            }
            if tools:
                session["tools"] = [{"type": "function", **asdict(t)} for t in tools]
            instructions = [m.content for m in messages if m.role in ("system", "developer")]
            if instructions:
                session["instructions"] = "\n".join(instructions)
            await send("session.update", session=session)
            for message in messages:
                if message.role in ("system", "developer"):
                    continue
                kind = "output_text" if message.role == "assistant" else "input_text"
                await send(
                    "conversation.item.create",
                    item={
                        "type": "message",
                        "role": message.role,
                        "content": [{"type": kind, "text": message.content}],
                    },
                )
            for frame in images:
                await send(
                    "conversation.item.create",
                    item={
                        "type": "message",
                        "role": "user",
                        "content": [image_part(frame)],
                    },
                )
            size = 0
            if audio is not None:
                async for chunk in audio:
                    if chunk:
                        size += len(chunk)
                        await send(
                            "input_audio_buffer.append",
                            audio=base64.b64encode(chunk).decode("ascii"),
                        )
            if size:
                await send("input_audio_buffer.commit")
            await send("response.create")
            while True:
                async with asyncio.timeout(60):
                    raw = await ws.recv()
                try:
                    event = json.loads(raw)
                except (TypeError, ValueError) as exc:
                    raise ProviderError("Realtime sent invalid JSON") from exc
                if not isinstance(event, dict):
                    raise ProviderError("Realtime sent a non-object payload")
                kind = event.get("type")
                if not isinstance(kind, str) or not kind:
                    raise ProviderError("Realtime sent an event without a type")
                if kind == "response.output_text.delta":
                    delta = event.get("delta")
                    if not isinstance(delta, str):
                        raise ProviderError("Realtime text delta was not a string")
                    self.timing.mark_token()
                    yield delta
                elif kind == "error":
                    err = event.get("error")
                    if isinstance(err, dict):
                        detail = err.get("code") or err.get("message") or "unknown"
                    elif isinstance(err, str):
                        detail = err or "unknown"
                    else:
                        detail = "unknown"
                    raise ProviderError(f"Realtime error: {str(detail)[:200]}")
                elif kind == "response.done":
                    response = event.get("response")
                    if not isinstance(response, dict):
                        raise ProviderError("Realtime response payload was not an object")
                    status = response.get("status")
                    if not isinstance(status, str):
                        raise ProviderError("Realtime response was missing status")
                    self.timing.mark_done()
                    if status != "completed":
                        raise ProviderError(f"Realtime response: {status}")
                    return


def create(model, config):
    return OpenAIRealtime(
        model,
        api_key=config.api_key("openai"),
        base_url=config.base_url("openai") or "https://api.openai.com/v1",
    )
