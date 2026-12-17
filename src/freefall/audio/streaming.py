"""Streaming speech-to-text over a provider WebSocket.

`openai:gpt-live-transcribe` uses OpenAI's Realtime transcription session:
audio is appended as it arrives during push to talk (raw PCM16, 24 kHz), so
at release there is only a commit and the tail of the transcription to wait
for instead of uploading the whole recording for a batch request.

If the stream fails (no key, unsupported account/model, network or a
provider error) the caller falls back to a normal batch transcription with
`OpenAIRealtimeTranscription.transcribe`, which uses the standard
`gpt-4o-mini-transcribe` fallback model over `/v1/audio/transcriptions`.
Nothing is planned or run before `input.audio.end`, as with early
transcription.
"""

from __future__ import annotations

import asyncio
import base64
import json
import ssl
import time
from urllib.parse import urlencode

import certifi
from websockets.asyncio.client import connect

from ..config import split_spec, ws_proxy
from .early import EarlyStats
from .stt import OpenAITranscription


def supports_streaming(spec: str) -> bool:
    """True when `spec` names the streaming transcription backend."""
    return split_spec(spec) == ("openai", "gpt-live-transcribe")


class OpenAIRealtimeTranscription(OpenAITranscription):
    """`openai:gpt-live-transcribe`: stream audio over the Realtime transcription
    WebSocket; `transcribe()` is the batch fallback with `fallback_model`."""

    def __init__(
        self,
        model: str,
        api_key: str | None,
        base_url: str,
        language: str = "",
        fallback_model: str = "gpt-4o-mini-transcribe",
    ):
        super().__init__(model, api_key, base_url, "openai", language)
        self.realtime_model = model
        self.fallback_model = fallback_model

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        """Batch transcription for when streaming is unavailable or failed."""
        model, self.model = self.model, self.fallback_model
        try:
            return await super().transcribe(pcm, rate)
        finally:
            self.model = model

    def streaming_turn(self, rate: int = 24000) -> OpenAIStreamingTurn:
        """A streaming turn for one push-to-talk recording."""
        return OpenAIStreamingTurn(self, rate)


class OpenAIStreamingTurn:
    """One recording streamed to the Realtime transcription session.

    feed(chunk, audio) after appending `chunk` to `audio`; take() at release:
    the transcript, or None when the caller should transcribe in batch.
    """

    def __init__(self, stt: OpenAIRealtimeTranscription, rate: int = 24000):
        self.stt = stt
        self.rate = rate
        self.stats = EarlyStats()
        self.partial = ""
        self.error: BaseException | None = None
        self._queue: asyncio.Queue[bytes | None] | None = None
        self._task: asyncio.Task | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def feed(self, chunk: bytes, _audio: bytes | bytearray) -> None:
        if self._task is None:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                return  # no event loop: the caller transcribes at the end as before
            self._queue = asyncio.Queue()
            self.stats.started = 1
            self._task = self._loop.create_task(self._run())
        if self._queue is not None and chunk:
            self._queue.put_nowait(bytes(chunk))

    def _url(self) -> str:
        base = self.stt.base_url.rstrip("/")
        if base.startswith("https://"):
            base = "wss://" + base[len("https://") :]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://") :]
        return f"{base}/realtime?{urlencode({'intent': 'transcription'})}"

    async def _recv(self, ws, timeout: float) -> dict:
        async with asyncio.timeout(timeout):
            raw = await ws.recv()
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise RuntimeError("unreadable realtime event")
        if event.get("type") == "error":
            err = event.get("error")
            message = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(f"realtime STT error: {message}"[:300])
        return event

    async def _run(self) -> str:
        if self.stt.key_missing:
            raise RuntimeError("no API key for STT openai")
        key = self.stt._key
        url = self._url()
        ssl_ctx = ssl.create_default_context(cafile=certifi.where()) if url.startswith("wss://") else None
        queue = self._queue
        assert queue is not None
        async with asyncio.timeout(10):
            async with connect(
                url,
                ssl=ssl_ctx,
                additional_headers={"Authorization": f"Bearer {key}"},
                proxy=ws_proxy(url),
                max_size=8 << 20,
            ) as ws:
                # Wait for the socket's opening event, then configure the
                # transcription session with manual turn commits.
                event = await self._recv(ws, 10)
                if event.get("type") == "error":
                    raise RuntimeError("realtime session error")
                while event.get("type") not in ("session.created", "session.updated"):
                    event = await self._recv(ws, 10)
                await ws.send(
                    json.dumps(
                        {
                            "type": "session.update",
                            "session": {
                                "type": "transcription",
                                "audio": {
                                    "input": {
                                        "format": {"type": "audio/pcm", "rate": self.rate},
                                        "transcription": {"model": self.stt.realtime_model},
                                        "turn_detection": None,
                                    }
                                },
                            },
                        }
                    )
                )
                while True:
                    event = await self._recv(ws, 10)
                    if event.get("type") == "session.updated":
                        break
                # Stream the audio as it arrives; an odd trailing byte of a
                # PCM16 frame is carried to the next chunk.
                odd = b""
                while True:
                    chunk = await queue.get()
                    if chunk is None:
                        break
                    data = odd + chunk
                    if len(data) % 2:
                        data, odd = data[:-1], data[-1:]
                    else:
                        odd = b""
                    if not data:
                        continue
                    await ws.send(
                        json.dumps(
                            {
                                "type": "input_audio_buffer.append",
                                "audio": base64.b64encode(data).decode("ascii"),
                            }
                        )
                    )
                if odd:
                    await ws.send(
                        json.dumps(
                            {
                                "type": "input_audio_buffer.append",
                                "audio": base64.b64encode(odd).decode("ascii"),
                            }
                        )
                    )
                await ws.send(json.dumps({"type": "input_audio_buffer.commit"}))
                item_id: str | None = None
                partials: dict[str, list[str]] = {}
                completed: dict[str, str] = {}
                failed: dict[str, object] = {}
                while True:
                    event = await self._recv(ws, 30)
                    kind = event.get("type")
                    if kind == "input_audio_buffer.committed":
                        item_id = event.get("item_id") or None
                        for delta in partials.get(item_id or "", []):
                            self.partial += delta
                    elif kind == "conversation.item.input_audio_transcription.delta":
                        delta = event.get("delta")
                        if isinstance(delta, str):
                            if event.get("item_id") == item_id:
                                self.partial += delta
                            else:
                                partials.setdefault(str(event.get("item_id")), []).append(delta)
                    elif kind == "conversation.item.input_audio_transcription.completed":
                        completed[str(event.get("item_id"))] = event.get("transcript") or ""
                    elif kind == "conversation.item.input_audio_transcription.failed":
                        failed[str(event.get("item_id"))] = event.get("error")
                    if item_id in failed and item_id is not None:
                        raise RuntimeError("realtime transcription failed")
                    if item_id in completed and item_id is not None:
                        return str(completed[item_id])
                    if item_id is None and len(completed) == 1 and len(failed) == 0:
                        return str(next(iter(completed.values())))

    async def take(self) -> str | None:
        task = self._task
        self._task = None
        if task is None:
            return None
        t0 = time.perf_counter()
        if self._queue is not None:
            self._queue.put_nowait(None)
        try:
            async with asyncio.timeout(40):
                text = await task
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # The stream could not transcribe: the caller transcribes the
            # whole recording with the batch fallback.
            self.error = exc
            return None
        self.stats.used = 1
        self.stats.wait_ms = (time.perf_counter() - t0) * 1000
        return text

    def cancel(self) -> None:
        task = self._task
        self._task = None
        if task is None:
            return
        if task.done():
            if not task.cancelled():
                task.exception()  # retrieved: no "never retrieved" warning
        else:
            task.cancel()
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
