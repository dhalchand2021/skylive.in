"""FluidVoice previews are provisional and belong to one recording."""
import asyncio
import json
import httpx
from freefall.audio.local_speech import LocalSpeechError

from test_early_stt import voiced
from test_server import HEADER, client, send, until


class Transcriber:
    def __init__(self, ignore_cancel=False):
        self.calls = []
        self.allow = asyncio.Event()
        self.ignore_cancel = ignore_cancel

    async def transcribe(self, pcm, rate):
        self.calls.append(pcm)
        try:
            await self.allow.wait()
        except asyncio.CancelledError:
            if not self.ignore_cancel:
                raise
        return "open the window"


async def audio(ws, duration=1100):
    pcm = voiced(duration)
    for offset in range(0, len(pcm), 960):
        await ws.send(HEADER.pack(2, 0, offset // 960 + 1) + pcm[offset:offset + 960])
    return pcm


def test_preview_is_provisional_and_final_uses_full_recording(monkeypatch):
    async def run():
        stt = Transcriber()
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: stt)
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            await send(ws, "input.audio.start", recording_id="one")
            pcm = await audio(ws)
            stt.allow.set()
            preview = await until(ws, "audio.transcript.partial", recording_id="one")
            assert preview["text"] == "open the window"
            assert not session.tasks.list()
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="open the window")
            assert stt.calls[-1] == pcm
    asyncio.run(run())


def test_stale_preview_is_suppressed_and_slow_requests_are_bounded(monkeypatch):
    async def run():
        stt = Transcriber(ignore_cancel=True)
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: stt)
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            await send(ws, "input.audio.start", recording_id="old")
            await audio(ws, 3200)
            await asyncio.sleep(0.05)
            assert len(stt.calls) == 1
            await session.stop()
            await send(ws, "input.audio.start", recording_id="new")
            await audio(ws)
            stt.allow.set()
            preview = await until(ws, "audio.transcript.partial")
            assert preview["recording_id"] == "new"
            assert not session.tasks.list()
    asyncio.run(run())


def test_other_speech_backends_do_not_emit_previews(monkeypatch):
    async def run():
        stt = Transcriber()
        stt.allow.set()
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: stt)
        async with client() as (ws, session):
            session.cfg.stt_early = "off"
            await send(ws, "input.audio.start", recording_id="one")
            await audio(ws)
            await asyncio.sleep(0.05)
            assert not stt.calls
            try:
                event = json.loads(await asyncio.wait_for(ws.recv(), 0.05))
            except TimeoutError:
                return
            assert event["type"] != "audio.transcript.partial"
    asyncio.run(run())


def test_fluidvoice_respects_early_transcription_disabled(monkeypatch):
    async def run():
        stt = Transcriber()
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: stt)
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            session.cfg.stt_early = "off"
            await send(ws, "input.audio.start", recording_id="one")
            await audio(ws)
            await asyncio.sleep(0.05)
            assert not stt.calls
    asyncio.run(run())


def test_release_waits_for_busy_preview_before_full_transcription(monkeypatch):
    async def run():
        started = asyncio.Event()
        allow_preview = asyncio.Event()
        calls = []

        class BusyTranscriber:
            async def transcribe(self, pcm, rate):
                calls.append(pcm)
                if len(calls) == 1:
                    started.set()
                    await allow_preview.wait()
                    return "incomplete"
                return "complete request"

        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: BusyTranscriber())
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            await send(ws, "input.audio.start", recording_id="one")
            pcm = await audio(ws)
            await asyncio.wait_for(started.wait(), 1)
            await send(ws, "input.audio.end")
            async with asyncio.timeout(1):
                while session.transcription is None:
                    await asyncio.sleep(0.005)
            await asyncio.sleep(0.05)
            assert len(calls) == 1
            assert not session.tasks.list()
            allow_preview.set()
            async with asyncio.timeout(3):
                while True:
                    event = json.loads(await ws.recv())
                    assert event["type"] != "audio.transcript.partial"
                    if event["type"] == "task.updated":
                        assert event["data"]["title"] == "complete request"
                        break
            assert calls[-1] == pcm
    asyncio.run(run())


def test_stop_cancels_preview_wait_after_release(monkeypatch):
    async def run():
        started = asyncio.Event()
        cancelled = asyncio.Event()
        calls = []

        class BlockedTranscriber:
            async def transcribe(self, pcm, rate):
                calls.append(pcm)
                started.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    cancelled.set()
                    raise

        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: BlockedTranscriber())
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            await send(ws, "input.audio.start", recording_id="one")
            await audio(ws)
            await asyncio.wait_for(started.wait(), 1)
            await send(ws, "input.audio.end")
            async with asyncio.timeout(1):
                while session.transcription is None:
                    await asyncio.sleep(0.005)
            await session.stop()
            assert cancelled.is_set()
            assert len(calls) == 1
            assert not session.tasks.list()
    asyncio.run(run())


def test_preview_timeout_still_transcribes_full_recording(monkeypatch):
    async def run():
        started = asyncio.Event()
        calls = []

        class BlockedTranscriber:
            async def transcribe(self, pcm, rate):
                calls.append(pcm)
                if len(calls) == 1:
                    started.set()
                    await asyncio.Future()
                return "complete request"

        monkeypatch.setattr("freefall.server.session.FLUIDVOICE_PREVIEW_TIMEOUT_S", 0.05)
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: BlockedTranscriber())
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            await send(ws, "input.audio.start", recording_id="one")
            pcm = await audio(ws)
            await asyncio.wait_for(started.wait(), 1)
            async with asyncio.timeout(1):
                while not session.partial_task.done():
                    await asyncio.sleep(0.005)
            pcm += await audio(ws)
            await asyncio.sleep(0.05)
            assert len(calls) == 1
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="complete request")
            assert len(calls) == 2
            assert calls[-1] == pcm
    asyncio.run(run())


def test_next_recording_does_not_preview_while_final_is_pending(monkeypatch):
    async def run():
        stt = Transcriber()
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: stt)
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            await send(ws, "input.audio.start", recording_id="first")
            await audio(ws)
            async with asyncio.timeout(1):
                while not stt.calls:
                    await asyncio.sleep(0.005)
            await send(ws, "input.audio.end")
            async with asyncio.timeout(1):
                while session.transcription is None:
                    await asyncio.sleep(0.005)
            await send(ws, "input.audio.start", recording_id="second")
            await audio(ws)
            await asyncio.sleep(0.05)
            assert len(stt.calls) == 1
            await send(ws, "input.audio.end")
            await until(ws, "error", code="audio_busy")
            stt.allow.set()
            await until(ws, "task.updated", title="open the window")
    asyncio.run(run())


def test_preview_timeout_after_release_still_transcribes_full_recording(monkeypatch):
    async def run():
        started = asyncio.Event()
        calls = []

        class SlowPreview:
            async def transcribe(self, pcm, rate):
                calls.append(pcm)
                if len(calls) == 1:
                    started.set()
                    await asyncio.Future()
                return "complete request"

        monkeypatch.setattr("freefall.server.session.FLUIDVOICE_PREVIEW_TIMEOUT_S", 0.05)
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: SlowPreview())
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            await send(ws, "input.audio.start", recording_id="one")
            pcm = await audio(ws)
            await asyncio.wait_for(started.wait(), 1)
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="complete request")
            assert len(calls) == 2
            assert calls[-1] == pcm
    asyncio.run(run())


def test_fluidvoice_failure_never_requests_unidentified_app_audio(monkeypatch):
    async def run():
        calls = []

        class FailedTranscriber:
            async def transcribe(self, pcm, rate):
                calls.append(pcm)
                raise LocalSpeechError("FluidVoice unavailable")

        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: FailedTranscriber())
        monkeypatch.setattr("freefall.server.session.local_speech.downloaded", lambda **kwargs: None)
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            session.cfg.stt_early = "off"
            await send(ws, "input.audio.start", recording_id="one")
            pcm = await audio(ws)
            await send(ws, "input.audio.end")
            error = await until(ws, "error", code="audio")
            assert error.get("speech_fallback") is not True
            assert calls == [pcm]
    asyncio.run(run())


def test_fluidvoice_failure_uses_downloaded_model_on_full_recording(monkeypatch):
    async def run():
        calls = []

        class TranscriberForSpec:
            def __init__(self, spec):
                self.spec = spec

            async def transcribe(self, pcm, rate):
                calls.append((self.spec, pcm))
                if self.spec == "fluidvoice":
                    raise LocalSpeechError("FluidVoice unavailable")
                return "complete request"

        monkeypatch.setattr("freefall.server.session.make_stt", lambda spec, cfg: TranscriberForSpec(spec))
        monkeypatch.setattr("freefall.server.session.local_speech.downloaded", lambda **kwargs: "parakeet")
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            session.cfg.stt_early = "off"
            await send(ws, "input.audio.start", recording_id="one")
            pcm = await audio(ws)
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="complete request")
            assert calls == [("fluidvoice", pcm), ("parakeet", pcm)]
    asyncio.run(run())


def test_http_timeout_in_preview_still_transcribes_full_recording(monkeypatch):
    async def run():
        calls = []

        class TimedOutTranscriber:
            async def transcribe(self, pcm, rate):
                calls.append(pcm)
                if len(calls) > 1:
                    return "complete request"
                try:
                    raise httpx.ReadTimeout("server still processing")
                except httpx.ReadTimeout as exc:
                    raise LocalSpeechError("FluidVoice timed out") from exc

        monkeypatch.setattr("freefall.server.session.make_stt", lambda *args: TimedOutTranscriber())
        async with client() as (ws, session):
            session.cfg.stt = "fluidvoice"
            await send(ws, "input.audio.start", recording_id="one")
            pcm = await audio(ws)
            async with asyncio.timeout(1):
                while session.partial_task is None or not session.partial_task.done():
                    await asyncio.sleep(0.005)
            await send(ws, "input.audio.end")
            await until(ws, "task.updated", title="complete request")
            assert len(calls) == 2
            assert calls[-1] == pcm
    asyncio.run(run())
