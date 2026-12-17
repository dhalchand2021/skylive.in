"""Streaming speech-to-text (audio/streaming.py): OpenAI Realtime
transcription over a WebSocket, with the batch fallback and the session's
push-to-talk wiring."""

from __future__ import annotations

import asyncio
import base64
import json
from contextlib import asynccontextmanager

import httpx
from websockets.asyncio.server import serve

from freefall.audio.early import EarlyTranscriber
from freefall.audio.streaming import OpenAIRealtimeTranscription, supports_streaming
from freefall.config import Config
from freefall.server.session import HEADER
from test_early_stt import RATE, CountingSTT, quiet, voiced
from test_server import client, send, until


def chunked(pcm: bytes, step: int = 960):
    return [pcm[i : i + step] for i in range(0, len(pcm), step)]


def test_only_the_realtime_model_uses_streaming():
    assert supports_streaming("openai:gpt-live-transcribe")
    assert not supports_streaming("openai:gpt-4o-mini-transcribe")
    assert not supports_streaming("deepseek:asr")


@asynccontextmanager
async def realtime_server(handler):
    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}/v1"


def test_streams_audio_and_returns_the_final_transcript():
    async def run():
        seen: dict = {"appends": bytearray()}

        async def handler(ws):
            seen["path"] = ws.request.path
            seen["auth"] = ws.request.headers.get("authorization")
            await ws.send(json.dumps({"type": "session.created", "session": {"id": "s1"}}))
            update = json.loads(await ws.recv())
            seen["update"] = update
            await ws.send(json.dumps({"type": "session.updated"}))
            while True:
                event = json.loads(await ws.recv())
                if event["type"] == "input_audio_buffer.append":
                    seen["appends"].extend(base64.b64decode(event["audio"]))
                elif event["type"] == "input_audio_buffer.commit":
                    break
            await ws.send(json.dumps({"type": "input_audio_buffer.committed", "item_id": "item_1"}))
            await ws.send(
                json.dumps(
                    {
                        "type": "conversation.item.input_audio_transcription.delta",
                        "item_id": "item_1",
                        "content_index": 0,
                        "delta": "search for ",
                    }
                )
            )
            await ws.send(
                json.dumps(
                    {
                        "type": "conversation.item.input_audio_transcription.completed",
                        "item_id": "item_1",
                        "content_index": 0,
                        "transcript": "search for jev",
                    }
                )
            )

        pcm = voiced(200) + b"\x00"  # an odd trailing byte must not break PCM16 framing
        async with realtime_server(handler) as base:
            stt = OpenAIRealtimeTranscription("gpt-live-transcribe", "test-key", base)
            turn = stt.streaming_turn(RATE)
            for c in chunked(pcm[:-1], 960):
                turn.feed(c, bytearray())
            # Feed the odd byte as part of the next chunk; the turn carries it.
            turn.feed(pcm[-1:], bytearray())
            text = await turn.take()
        assert text == "search for jev"
        assert "intent=transcription" in seen["path"]
        assert seen["auth"] == "Bearer test-key"
        session = seen["update"]["session"]
        assert seen["update"]["type"] == "session.update"
        assert session["type"] == "transcription"
        assert session["audio"]["input"]["format"] == {"type": "audio/pcm", "rate": RATE}
        assert session["audio"]["input"]["transcription"]["model"] == "gpt-live-transcribe"
        assert session["audio"]["input"]["turn_detection"] is None
        assert bytes(seen["appends"]) == pcm
        assert (turn.stats.started, turn.stats.used) == (1, 1)
        assert turn.partial == "search for "

    asyncio.run(run())


def test_a_provider_error_falls_back_to_batch_transcription(monkeypatch):
    async def run():
        async def handler(ws):
            await ws.send(json.dumps({"type": "session.created", "session": {"id": "s1"}}))
            await ws.recv()
            await ws.send(json.dumps({"type": "error", "error": {"message": "model not available"}}))
            await asyncio.sleep(0.05)

        async with realtime_server(handler) as base:
            stt = OpenAIRealtimeTranscription("gpt-live-transcribe", "test-key", base)
            turn = stt.streaming_turn(RATE)
            turn.feed(voiced(100), bytearray())
            assert await turn.take() is None
            assert turn.error is not None and "model not available" in str(turn.error)

        # The batch fallback uses the standard transcription model and form.
        requests = []

        def respond(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, json={"text": "batch answer"})

        mock = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        monkeypatch.setattr("freefall.audio.stt.client", lambda _base: mock)
        try:
            assert await stt.transcribe(voiced(100), RATE) == "batch answer"
        finally:
            await mock.aclose()
        body = requests[0].content.decode("latin-1")
        assert 'name="model"' in body and "gpt-4o-mini-transcribe" in body
        assert stt.model == "gpt-live-transcribe"  # restored after the fallback

    asyncio.run(run())


def test_missing_key_makes_the_turn_fall_back_without_connecting():
    async def run():
        stt = OpenAIRealtimeTranscription("gpt-live-transcribe", None, "http://127.0.0.1:9/v1")
        turn = stt.streaming_turn(RATE)
        turn.feed(voiced(50), bytearray())
        assert await turn.take() is None
        assert turn.error is not None and "no API key" in str(turn.error)

    asyncio.run(run())


def test_cancel_drops_the_stream():
    async def run():
        async def handler(ws):
            await ws.send(json.dumps({"type": "session.created", "session": {"id": "s1"}}))
            await ws.recv()
            await ws.send(json.dumps({"type": "session.updated"}))
            try:
                while True:
                    await ws.recv()
            except Exception:
                pass

        async with realtime_server(handler) as base:
            stt = OpenAIRealtimeTranscription("gpt-live-transcribe", "test-key", base)
            turn = stt.streaming_turn(RATE)
            turn.feed(voiced(100), bytearray())
            await asyncio.sleep(0.05)
            turn.cancel()
            assert await turn.take() is None
            assert turn.stats.used == 0

    asyncio.run(run())


class FakeTurn:
    def __init__(self, stt):
        self.stt = stt
        self.fed = bytearray()

    def feed(self, chunk, audio):
        self.fed.extend(chunk)

    async def take(self):
        self.stt.turns_taken += 1
        return self.stt.text

    def cancel(self):
        self.stt.turns_cancelled += 1


class FakeStreamingSTT:
    name = "openai:gpt-live-transcribe"

    def __init__(self, text="search for jev"):
        self.text = text
        self.turns = 0
        self.turns_taken = 0
        self.turns_cancelled = 0
        self.last_turn: FakeTurn | None = None
        self.batch_calls = 0

    def streaming_turn(self, rate=24000):
        self.turns += 1
        self.last_turn = FakeTurn(self)
        return self.last_turn

    async def transcribe(self, pcm, rate):
        self.batch_calls += 1
        return self.text


def test_push_to_talk_streams_audio_while_the_keys_are_held(monkeypatch):
    stt = FakeStreamingSTT()

    async def run():
        async with client() as (ws, s):
            s.cfg.stt = "openai:gpt-live-transcribe"
            seq = 1
            pcm = voiced(300) + quiet(100)
            for c in chunked(pcm, 960):
                await ws.send(HEADER.pack(2, 0, seq) + c)
                seq += 1
            await asyncio.sleep(0.05)
            # Nothing starts before release, but the audio has been streamed.
            assert stt.turns == 1 and stt.last_turn is not None and bytes(stt.last_turn.fed) == pcm
            assert s.job is None and not s.tasks.list()
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="search for jev")
            assert stt.turns_taken == 1 and stt.batch_calls == 0

    monkeypatch.setattr("freefall.server.session.make_stt", lambda *a, **kw: stt)
    asyncio.run(run())


def test_early_off_uses_batch_transcription_instead_of_streaming(monkeypatch):
    stt = FakeStreamingSTT()

    async def run():
        async with client() as (ws, s):
            s.cfg.stt = "openai:gpt-live-transcribe"
            s.cfg.stt_early = "off"
            seq = 1
            for c in chunked(voiced(200) + quiet(100), 960):
                await ws.send(HEADER.pack(2, 0, seq) + c)
                seq += 1
            assert s.early is None and stt.turns == 0
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="search for jev")
            assert stt.batch_calls == 1 and stt.turns == 0

    monkeypatch.setattr("freefall.server.session.make_stt", lambda *a, **kw: stt)
    asyncio.run(run())


def test_speaking_again_cancels_the_in_flight_early_run():
    async def run():
        stt = CountingSTT(delay=5.0)
        early = EarlyTranscriber(stt, RATE)
        audio = bytearray()
        for c in (voiced(600), quiet(300)):
            for i in range(0, len(c), RATE * 2 // 50):
                piece = c[i : i + RATE * 2 // 50]
                audio.extend(piece)
                early.feed(piece, audio)
        assert early.stats.started == 1 and early._task is not None
        # They speak again: the cloud request in flight is cancelled at once,
        # not left to finish a transcript that will be thrown away.
        resumed = voiced(100)
        for i in range(0, len(resumed), RATE * 2 // 50):
            piece = resumed[i : i + RATE * 2 // 50]
            audio.extend(piece)
            early.feed(piece, audio)
        assert early.stats.discarded >= 1 and early._task is None
        assert await early.take() is None

    asyncio.run(run())


def test_config_accepts_the_realtime_model():
    cfg = Config(stt="openai:gpt-live-transcribe")
    assert supports_streaming(cfg.stt)
