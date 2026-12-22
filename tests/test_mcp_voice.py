"""One utterance, two local decisions. No display, microphone or speech model required."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from freefall.mcp import build, voice

MODEL = "whisper:small"
TEXT = "打开记事本"
SPEECH = b"\x00\x10\x00\xf0" * 240  # 30 ms at 16 kHz
QUIET = bytes(len(SPEECH))


class FakeDialog:
    def __init__(self):
        self.action = "record"
        self.decision = "share"
        self.reviewed = None
        self.closed = False
        self.release = None

    def poll(self):
        action, self.action = self.action, None
        return action

    def recording(self):
        pass

    def transcribing(self):
        pass

    def review(self, text):
        self.reviewed = text
        self.action = self.decision

    def close(self):
        self.closed = True


@pytest.fixture
def dialog(monkeypatch):
    ui = FakeDialog()
    ui.chunks = [SPEECH] * 20 + [QUIET] * 30
    ui.opened = asyncio.Event()
    ui.released = False
    ui.transcribe = AsyncMock(return_value=TEXT)

    async def microphone():
        ui.opened.set()
        try:
            for chunk in ui.chunks:
                yield chunk, 16000
        finally:
            ui.released = True

    monkeypatch.setattr(voice, "problem", lambda model: None)
    monkeypatch.setattr(voice, "Dialog", lambda: ui)
    monkeypatch.setattr(voice, "mic_chunks", microphone)
    monkeypatch.setattr(voice, "LocalTranscription", lambda model: ui)
    return ui


def test_listen_is_opt_in_and_has_no_client_side_settings(dialog):
    async def run():
        assert all(tool.name != "freefall_listen" for tool in await build().list_tools())
        server = build(voice_model=MODEL)
        tool = next(t for t in await server.list_tools() if t.name == "freefall_listen")
        assert not tool.inputSchema.get("properties")
        assert not dialog.opened.is_set()

    asyncio.run(run())


@pytest.mark.parametrize(
    "options", [{"http": True, "voice_model": MODEL}, {"voice_model": "openai:whisper-1"}, {"voice_model": "unknown"}]
)
def test_voice_rejects_http_and_unknown_or_hosted_models(options):
    with pytest.raises(ValueError):
        build(**options)


def test_cancel_before_record_never_opens_the_microphone(dialog):
    dialog.action = "cancel"
    result = asyncio.run(voice.VoiceInput(MODEL).listen())
    assert result == {"status": "cancelled", "text": ""}
    assert dialog.closed and not dialog.opened.is_set()
    dialog.transcribe.assert_not_awaited()


def test_push_to_talk_keeps_pauses_until_release(dialog, monkeypatch):
    dialog.release = asyncio.Event()

    async def microphone():
        for chunk in [SPEECH] * 20 + [QUIET] * 30 + [SPEECH] * 15:
            yield chunk, 16000
        dialog.release.set()
        yield QUIET, 16000
        pytest.fail("read past the key release")

    monkeypatch.setattr(voice, "mic_chunks", microphone)
    assert asyncio.run(voice.VoiceInput(MODEL).listen()) == {"status": "shared", "text": TEXT}
    dialog.transcribe.assert_awaited_once_with(SPEECH * 20 + QUIET * 30 + SPEECH * 15, 16000)


def test_cli_requires_a_local_model_and_stdio():
    from freefall.cli import build_parser

    parser = build_parser()
    assert parser.parse_args(["mcp"]).voice_model is None
    assert parser.parse_args(["mcp", "--voice-model", MODEL]).voice_model == MODEL
    with pytest.raises(SystemExit):
        parser.parse_args(["mcp", "--http", "127.0.0.1:8766", "--voice-model", MODEL])


def test_instant_release_does_not_open_a_device(dialog):
    release = asyncio.Event()
    release.set()
    assert asyncio.run(voice.record_once(release)) == b""
    assert not dialog.opened.is_set()


def test_releasing_f8_closes_a_stalled_device(dialog, monkeypatch):
    async def microphone():
        try:
            yield SPEECH, 16000
            dialog.opened.set()
            await asyncio.Event().wait()
        finally:
            dialog.released = True

    async def run():
        release = asyncio.Event()
        async with asyncio.timeout(3):
            task = asyncio.create_task(voice.record_once(release))
            await dialog.opened.wait()
            release.set()
            assert await task == SPEECH

    monkeypatch.setattr(voice, "mic_chunks", microphone)
    asyncio.run(run())
    assert dialog.released


def test_prompt_excludes_screen_access_but_stop_still_works(dialog):
    bridge = AsyncMock()
    bridge.call.return_value = {"stopped": True}
    dialog.decision = None

    async def run():
        async with create_connected_server_and_client_session(build(bridge, voice_model=MODEL)) as c:
            async with asyncio.timeout(4):
                pending = asyncio.create_task(c.call_tool("freefall_listen", {}))
                while not dialog.reviewed:
                    await asyncio.sleep(0.01)
                assert (await c.call_tool("freefall_observe", {})).isError
                assert (await c.call_tool("freefall_act", {"lines": ["click 1 1"]})).isError
                assert not (await c.call_tool("freefall_stop", {})).isError
                assert json.loads((await pending).content[0].text) == {"status": "cancelled", "text": ""}

    asyncio.run(run())
    bridge.call.assert_awaited_once_with("stop")
    assert dialog.closed


@pytest.mark.parametrize("decision", ["share", "cancel"])
def test_only_a_locally_shared_transcript_reaches_the_client(dialog, decision):
    dialog.decision = decision

    async def run():
        async with create_connected_server_and_client_session(build(voice_model=MODEL)) as client:
            return await client.call_tool("freefall_listen", {})

    result = asyncio.run(run())
    assert not result.isError
    assert dialog.reviewed == TEXT and dialog.closed and dialog.released
    dialog.transcribe.assert_awaited_once()
    data = json.loads(result.content[0].text)
    if decision == "share":
        assert data == {"status": "shared", "text": TEXT}
    else:
        assert data == {"status": "cancelled", "text": ""}
        assert TEXT not in str(result)


def test_silence_is_not_transcribed(dialog):
    dialog.chunks = [QUIET] * 1000
    result = asyncio.run(voice.VoiceInput(MODEL).listen())
    assert result == {"status": "silence", "text": ""}
    assert dialog.closed and dialog.released and dialog.reviewed is None
    dialog.transcribe.assert_not_awaited()


def test_stop_is_not_shared_as_a_new_command(dialog):
    dialog.transcribe.return_value = "Stop!"
    assert asyncio.run(voice.VoiceInput(MODEL).listen()) == {"status": "stop", "text": ""}
    assert dialog.closed and dialog.released and dialog.reviewed is None


def test_overlong_speech_is_not_submitted_as_a_partial_command(dialog):
    dialog.chunks = [SPEECH] * 700
    assert asyncio.run(voice.VoiceInput(MODEL).listen()) == {"status": "timeout", "text": ""}
    assert dialog.closed and dialog.released and dialog.reviewed is None
    dialog.transcribe.assert_not_awaited()


@pytest.mark.parametrize("cancel_task", [False, True])
def test_busy_then_stop_or_cancel_releases_a_stalled_mic(dialog, monkeypatch, cancel_task):
    async def stalled():
        dialog.opened.set()
        try:
            await asyncio.Event().wait()
            yield QUIET, 16000
        finally:
            dialog.released = True

    microphone = Mock(side_effect=stalled)
    monkeypatch.setattr(voice, "mic_chunks", microphone)

    async def run():
        source = voice.VoiceInput(MODEL)
        task = asyncio.create_task(source.listen())
        async with asyncio.timeout(3):
            await dialog.opened.wait()
            assert await source.listen() == {"status": "busy", "text": ""}
            microphone.assert_called_once()
            if cancel_task:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                source.stop()
                assert await task == {"status": "cancelled", "text": ""}
            assert dialog.closed and dialog.released

    asyncio.run(run())


def test_transcription_error_does_not_expose_private_details(dialog):
    dialog.transcribe.side_effect = RuntimeError("private model path")

    async def run():
        async with create_connected_server_and_client_session(build(voice_model=MODEL)) as client:
            return await client.call_tool("freefall_listen", {})

    result = asyncio.run(run())
    assert result.isError and "private model path" not in str(result)
    assert dialog.closed and dialog.released and dialog.reviewed is None
