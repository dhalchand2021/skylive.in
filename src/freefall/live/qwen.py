"""Qwen Omni Realtime backend (Alibaba Cloud Model Studio / DashScope).

WebSocket endpoint `wss://dashscope.aliyuncs.com/api-ws/v1/realtime` with
`Authorization: Bearer $DASHSCOPE_API_KEY` (override with
`base_urls.dashscope` or `FREEFALL_DASHSCOPE_BASE_URL`, e.g. an international
or workspace-specific endpoint). Audio goes in as 16 kHz PCM16, screen frames
go in through `input_image_buffer.append` (JPEG, raw base64, at most 256 KB
base64, after some audio), tool calls arrive OpenAI-style on `response.done`.

Two DashScope specifics shape the wire protocol:

- Images only travel with the audio buffer when it is committed, so a turn
  that carries a screen frame (typed text or tool results) is sent as a
  manual commit: clear the buffer, disable VAD, append any function outputs
  and the silence + image, commit, then on `input_audio_buffer.committed`
  clear again, ask for the response and restore semantic VAD.
- Voice input uses semantic VAD; input transcription streams cumulative
  previews in `text` + `stash`, converted here to append-style deltas.
"""

from __future__ import annotations

import asyncio
import base64
import json
import ssl
from collections import deque
from contextlib import suppress
from io import BytesIO
from typing import Any, AsyncIterator, Sequence
from urllib.parse import urlencode

import certifi
from PIL import Image
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from ..config import ws_proxy
from ..providers.base import ProviderError
from ..types import Frame, ToolSpec
from .base import LiveEvent, Usage, resample_pcm16

DEFAULT_MODEL = "qwen3.8-omni-flash-realtime"
DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/api-ws/v1"
OUT_RATE = 24_000
_TEXT_DELTAS = (
    "response.text.delta",
    "response.output_text.delta",
    "response.audio_transcript.delta",
    "response.output_audio_transcript.delta",
)
_AUDIO_DELTAS = ("response.audio.delta", "response.output_audio.delta")
# Docs: JPEG base64 at most 256 KB; keep a margin below the hard cap.
MAX_IMAGE_B64 = 250 * 1024
# A manual commit is acknowledged with input_audio_buffer.committed; if the
# ack never arrives, restore VAD so mic audio and frames are not stuck.
COMMIT_ACK_TIMEOUT_S = 5.0
SILENCE_20MS_B64 = base64.b64encode(b"\0" * 640).decode("ascii")

_CLEAR = {"type": "input_audio_buffer.clear"}
_COMMIT = {"type": "input_audio_buffer.commit"}
_RESPONSE_CREATE = {"type": "response.create"}
_DISABLE_VAD = {"type": "session.update", "session": {"turn_detection": None}}
_SILENCE_APPEND = {"type": "input_audio_buffer.append", "audio": SILENCE_20MS_B64}


def usage_from(u: dict[str, Any]) -> Usage:
    """DashScope response usage -> Usage (`video_tokens` are screen images)."""
    i = u.get("input_tokens_details") or u.get("input_token_details") or {}
    o = u.get("output_tokens_details") or u.get("output_token_details") or {}
    out = Usage(
        in_text=int(i.get("text_tokens") or 0),
        in_audio=int(i.get("audio_tokens") or 0),
        in_image=int(i.get("video_tokens") or i.get("image_tokens") or 0),
        out_text=int(o.get("text_tokens") or 0),
        out_audio=int(o.get("audio_tokens") or 0),
    )
    if not i and u.get("input_tokens"):
        out.in_text = int(u["input_tokens"])
    if not o and u.get("output_tokens"):
        out.out_text = int(u["output_tokens"])
    return out


def _encoded_len(raw_bytes: int) -> int:
    return 4 * ((raw_bytes + 2) // 3)


def encode_image(frame: Frame) -> str | None:
    """JPEG base64 for `input_image_buffer.append`, recompressed when too big."""
    raw = frame.jpeg
    if not raw:
        return None
    if _encoded_len(len(raw)) <= MAX_IMAGE_B64:
        return base64.b64encode(raw).decode("ascii")
    try:
        with Image.open(BytesIO(raw)) as im:
            img = im.convert("RGB")
    except Exception:
        return None
    for scale in (1.0, 0.85, 0.7, 0.55, 0.4, 0.3, 0.2):
        size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
        target = img if size == img.size else img.resize(size, Image.Resampling.LANCZOS)
        for quality in (85, 75, 65, 55, 45, 35, 25):
            buf = BytesIO()
            target.save(buf, "JPEG", quality=quality, optimize=True)
            data = buf.getvalue()
            if _encoded_len(len(data)) <= MAX_IMAGE_B64:
                return base64.b64encode(data).decode("ascii")
    return None


class QwenOmniBackend:
    max_fps = 1.0
    burst_fps = 1.0
    audio_rate = 16_000
    prefers_crops = False  # each image is committed into the conversation item
    fresh_frame_on_reply = True
    vendor = "qwen"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        *,
        api_key: str | None,
        base_url: str = DEFAULT_BASE_URL,
        silence_ms: int | None = 800,
        speak: bool = False,
        voice: str | None = None,
        transcribe: str | None = "qwen3-asr-flash-realtime",
    ):
        if not api_key:
            raise ProviderError("no DashScope API key (set DASHSCOPE_API_KEY)")
        self.model = model or DEFAULT_MODEL
        self.name = f"qwen:{self.model}"
        self._key = api_key
        self.base_url = base_url.rstrip("/")
        self.silence_ms = max(200, min(6000, int(silence_ms if silence_ms is not None else 800)))
        self.speak = speak
        self.voice = voice
        self.transcribe = transcribe
        self._ws = None
        self._cm = None
        self._lock = asyncio.Lock()
        self._resumed = asyncio.Event()
        self._resumed.set()
        self._pending = False
        self._pending_timer: asyncio.Task | None = None
        self._last_image: str | None = None
        self._buffer_has_audio = False
        self._batch_ids: list[str] = []
        self._batch_outputs: dict[str, dict] = {}
        self._pending_calls: set[str] = set()
        self._answered_calls: set[str] = set()
        self._asr_preview = ""
        self.frames_sent = 0
        self.reconnects = 0

    def url(self) -> str:
        base = self.base_url
        if base.startswith("https://"):
            base = "wss://" + base[len("https://") :]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://") :]
        if not base.endswith("/realtime"):
            base += "/realtime"
        return base + "?" + urlencode({"model": self.model})

    def _vad(self) -> dict:
        return {"type": "semantic_vad", "silence_duration_ms": self.silence_ms}

    def _vad_update(self) -> dict:
        return {"type": "session.update", "session": {"turn_detection": self._vad()}}

    def session_update(self, system: str, tools: Sequence[ToolSpec]) -> dict:
        session: dict[str, Any] = {
            "modalities": ["text", "audio"] if self.speak else ["text"],
            "instructions": system,
            "audio": {
                "input": {"format": {"type": "pcm", "sample_rate": self.audio_rate}},
                "output": {"format": {"type": "pcm", "sample_rate": OUT_RATE}},
            },
            "turn_detection": self._vad(),
        }
        if self.voice:
            session["voice"] = self.voice
        if self.transcribe:
            session["input_audio_transcription"] = {"model": self.transcribe}
        if tools:
            session["tools"] = [
                {
                    "type": "function",
                    "function": {"name": t.name, "description": t.description, "parameters": t.parameters},
                }
                for t in tools
            ]
        return {"type": "session.update", "session": session}

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        url = self.url()
        self._cm = connect(
            url,
            ssl=ssl.create_default_context(cafile=certifi.where()),
            additional_headers={"Authorization": f"Bearer {self._key}"},
            max_size=16 << 20,
            proxy=ws_proxy(url),
        )
        self._ws = await self._cm.__aenter__()
        async with self._lock:
            self._reset_pending_locked()
            self._last_image = None
            self._batch_ids = []
            self._batch_outputs = {}
            self._answered_calls = set()
            self._asr_preview = ""
            await self._wire_send_locked(self.session_update(system, tools))

    def _reset_pending_locked(self) -> None:
        timer, self._pending_timer = self._pending_timer, None
        if timer is not None and timer is not asyncio.current_task():
            timer.cancel()
        self._pending = False
        self._pending_calls.clear()
        self._buffer_has_audio = False
        self._resumed.set()

    async def _wire_send_locked(self, payload: dict) -> None:
        if self._ws is None:
            raise ProviderError("Qwen realtime WebSocket is not connected")
        await self._ws.send(json.dumps(payload))

    async def _send_msgs_locked(self, msgs: Sequence[dict]) -> None:
        for msg in msgs:
            await self._wire_send_locked(msg)

    def _user_text_item(self, text: str) -> dict:
        return {
            "type": "conversation.item.create",
            "item": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]},
        }

    def _manual_msgs(self, image: str, before_commit: Sequence[dict], after_commit: Sequence[dict] = ()) -> list[dict]:
        return [
            _CLEAR,
            _DISABLE_VAD,
            *before_commit,
            _SILENCE_APPEND,
            {"type": "input_image_buffer.append", "image": image},
            _COMMIT,
            *after_commit,
        ]

    async def _start_manual_locked(self, msgs: Sequence[dict], call_ids: Sequence[str] = ()) -> None:
        self._pending = True
        self._pending_calls = set(call_ids)
        self._resumed.clear()
        try:
            await self._send_msgs_locked(msgs)
        except BaseException:
            self._pending = False
            self._pending_calls.clear()
            self._resumed.set()
            raise
        timer, self._pending_timer = self._pending_timer, None
        if timer is not None and not timer.done():
            timer.cancel()
        self._pending_timer = asyncio.create_task(self._commit_timeout())

    async def _commit_timeout(self) -> None:
        try:
            await asyncio.sleep(COMMIT_ACK_TIMEOUT_S)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if not self._pending:
                return
            self._pending = False
            self._pending_timer = None
            self._pending_calls.clear()
            self._buffer_has_audio = False
            try:
                await self._send_msgs_locked([_CLEAR, _RESPONSE_CREATE, self._vad_update()])
            except Exception:
                pass
            finally:
                self._resumed.set()

    async def _finish_pending_locked(self, with_response: bool = True) -> None:
        if not self._pending:
            return
        self._pending = False
        timer, self._pending_timer = self._pending_timer, None
        if timer is not None and timer is not asyncio.current_task():
            timer.cancel()
        if with_response and self._pending_calls:
            self._answered_calls.update(self._pending_calls)
        self._pending_calls.clear()
        self._buffer_has_audio = False
        msgs = [_CLEAR]
        if with_response:
            msgs.append(_RESPONSE_CREATE)
        msgs.append(self._vad_update())
        try:
            await self._send_msgs_locked(msgs)
        finally:
            self._resumed.set()

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        if self._pending or not pcm:
            return
        chunk = resample_pcm16(pcm, rate, self.audio_rate)
        if not chunk:
            return
        payload = {"type": "input_audio_buffer.append", "audio": base64.b64encode(chunk).decode("ascii")}
        async with self._lock:
            if self._pending:
                return
            await self._wire_send_locked(payload)
            self._buffer_has_audio = True

    async def stage_frame(self, frame: Frame) -> bool:
        """Cache a frame for the next manual turn without sending it yet."""
        if "crop" in frame.meta:
            return False
        image = encode_image(frame)
        if image is None:
            return False
        async with self._lock:
            self._last_image = image
        return True

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        if "crop" in frame.meta:
            return False
        image = encode_image(frame)
        if image is None:
            return False
        async with self._lock:
            self._last_image = image
            if self._pending:
                return False
            if not self._buffer_has_audio:
                # Image buffer entries only commit alongside audio.
                await self._wire_send_locked(_SILENCE_APPEND)
                self._buffer_has_audio = True
            await self._wire_send_locked({"type": "input_image_buffer.append", "image": image})
            self.frames_sent += 1
            return True

    async def send_text(self, text: str) -> None:
        while True:
            async with self._lock:
                if not self._pending:
                    if self._last_image:
                        msgs = self._manual_msgs(self._last_image, (), (self._user_text_item(text),))
                        await self._start_manual_locked(msgs)
                    else:
                        await self._send_msgs_locked([self._user_text_item(text), _RESPONSE_CREATE])
                    return
                ev = self._resumed
            await ev.wait()

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        output = {
            "type": "conversation.item.create",
            "item": {"type": "function_call_output", "call_id": call_id, "output": json.dumps(result)},
        }
        msgs: list[dict] | None = None
        call_ids: list[str] = []
        while True:
            async with self._lock:
                if msgs is None:
                    if call_id in self._pending_calls or call_id in self._answered_calls:
                        return
                    if self._batch_ids and call_id in self._batch_ids:
                        if call_id in self._batch_outputs:
                            return
                        self._batch_outputs[call_id] = output
                        if any(cid not in self._batch_outputs for cid in self._batch_ids):
                            return
                        call_ids = list(self._batch_ids)
                        msgs = [self._batch_outputs[cid] for cid in self._batch_ids]
                        self._batch_ids = []
                        self._batch_outputs = {}
                    else:
                        call_ids = [call_id]
                        msgs = [output]
                if not self._pending:
                    if self._last_image:
                        batch = self._manual_msgs(self._last_image, msgs)
                        await self._start_manual_locked(batch, call_ids)
                    else:
                        await self._send_msgs_locked([*msgs, _RESPONSE_CREATE])
                        self._answered_calls.update(call_ids)
                    return
                ev = self._resumed
            await ev.wait()

    async def events(self) -> AsyncIterator[LiveEvent]:
        cancelled: set[str] = set()
        recent_cancellations: deque[tuple[str, str]] = deque(maxlen=64)
        while True:
            try:
                raw = await self._ws.recv()
            except ConnectionClosed as exc:
                yield LiveEvent("error", text=f"closed ({exc.code})")
                yield LiveEvent("closed")
                return
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", "replace")
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            kind = ev.get("type", "")
            if kind == "input_audio_buffer.cleared":
                self._buffer_has_audio = False
            elif kind == "input_audio_buffer.committed":
                if self._pending:
                    try:
                        async with self._lock:
                            await self._finish_pending_locked(True)
                    except Exception as exc:
                        yield LiveEvent("error", text=f"resume failed: {type(exc).__name__}")
                else:
                    self._buffer_has_audio = False
            elif kind in _TEXT_DELTAS or kind in _AUDIO_DELTAS:
                response_id = ev.get("response_id")
                if isinstance(response_id, str) and response_id in cancelled:
                    continue
                if kind in _TEXT_DELTAS:
                    yield LiveEvent("transcript_out", text=ev.get("delta", ""))
                else:
                    yield LiveEvent("audio_out", audio=base64.b64decode(ev.get("delta", "")))
            elif kind == "conversation.item.input_audio_transcription.delta":
                preview = (ev.get("text") or "") + (ev.get("stash") or "")
                prev = self._asr_preview
                if preview.startswith(prev):
                    suffix = preview[len(prev) :]
                    self._asr_preview = preview
                    if suffix:
                        yield LiveEvent("transcript_in", text=suffix)
                elif not prev.startswith(preview):
                    self._asr_preview = preview
            elif kind == "conversation.item.input_audio_transcription.completed":
                self._asr_preview = ""
                transcript = ev.get("transcript") or ""
                if transcript:
                    yield LiveEvent("transcript_in", text=transcript, final=True)
            elif kind == "conversation.item.input_audio_transcription.failed":
                self._asr_preview = ""
            elif kind == "input_audio_buffer.speech_started":
                self._asr_preview = ""
                yield LiveEvent("activity", active=True)
            elif kind == "input_audio_buffer.speech_stopped":
                yield LiveEvent("activity", active=False)
            elif kind == "response.done":
                resp = ev.get("response") or {}
                status = resp.get("status")
                response_id = resp.get("id")
                if status == "cancelled":
                    if isinstance(response_id, str) and response_id:
                        event_id = ev.get("event_id")
                        if isinstance(event_id, str) and event_id:
                            key = (response_id, event_id)
                            if key in recent_cancellations:
                                continue
                            recent_cancellations.append(key)
                        cancelled.add(response_id)
                    yield LiveEvent("interrupted")
                elif status not in (None, "completed"):
                    detail = resp.get("status_details") or resp.get("error") or status
                    yield LiveEvent("error", text=f"response {status}: {str(detail)[:160]}")
                calls: list[tuple[str, str, dict]] = []
                response_cancelled = status == "cancelled" or (
                    isinstance(response_id, str) and response_id in cancelled
                )
                for item in [] if response_cancelled else resp.get("output") or []:
                    if item.get("type") != "function_call":
                        continue
                    if item.get("status") not in (None, "", "completed"):
                        continue
                    try:
                        args = json.loads(item.get("arguments") or "{}")
                    except (TypeError, ValueError):
                        args = {"_raw": item.get("arguments")}
                    if not isinstance(args, dict):
                        args = {"_raw": args}
                    calls.append((str(item.get("call_id") or ""), str(item.get("name") or ""), args))
                if calls:
                    self._batch_ids = [cid for cid, _, _ in calls]
                    self._batch_outputs = {}
                    for cid, name, args in calls:
                        yield LiveEvent("tool_call", call_id=cid, name=name, args=args)
                if resp.get("usage"):
                    yield LiveEvent("usage", usage=usage_from(resp["usage"]))
                yield LiveEvent("turn_complete")
            elif kind == "error":
                err = ev.get("error") or {}
                msg = str(err.get("code") or err.get("message") or ev.get("message") or "error")
                if self._pending:
                    with suppress(Exception):
                        async with self._lock:
                            await self._finish_pending_locked(False)
                yield LiveEvent("error", text=msg)

    async def close(self) -> None:
        timer = self._pending_timer
        self._pending_timer = None
        if timer is not None and not timer.done():
            timer.cancel()
        self._pending = False
        self._resumed.set()
        cm, self._cm, self._ws = self._cm, None, None
        if cm is not None:
            with suppress(Exception):
                await cm.__aexit__(None, None, None)


def create(model: str, config, **kw) -> QwenOmniBackend:
    return QwenOmniBackend(
        model or DEFAULT_MODEL,
        api_key=config.api_key("dashscope"),
        base_url=config.base_url("dashscope") or DEFAULT_BASE_URL,
        **kw,
    )
