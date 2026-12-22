import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall import cli
from freefall.audio.stream import Recording
from freefall.audio.voice import VoicePipeline
from freefall.decide.local import LocalDecider
from freefall.navigation import decide, PHRASES
from freefall.windows_focus import speech_profile
from test_voice_local import _fake_capture


def test_known_actions_and_profiles():
    for key, phrases in PHRASES.items():
        for text in (*phrases, key.value):
            assert decide(text).action == key
            assert decide(text).intent.kind in ("scroll", "press")
    assert speech_profile("auto", "Code.exe") == "gigaam-gguf:dev"
    assert speech_profile("auto", "unknown.exe") == "gigaam:v4-stream"
    assert speech_profile("gigaam:v4", "Code.exe") == "gigaam:v4"


@pytest.mark.parametrize(
    "text",
    [
        "не листай вниз",
        "scroll up and click",
        "say next tab",
        "scroll down?",
        "press command+q",
        "zoom in\nscroll down",
        "«листай вниз»",
    ],
)
def test_no_free_form_actions(text):
    assert decide(text) is None


@pytest.mark.parametrize("phrase", ["следующая вкладка", "zoom out", "листай вверх", "не листай вверх"])
def test_cli_local_navigation_never_plans(tmp_path, monkeypatch, capsys, phrase):
    _fake_capture(monkeypatch)
    monkeypatch.setattr("freefall.brain.Brain.run", AsyncMock(side_effect=AssertionError("planner called")))
    args = cli.build_parser().parse_args(
        ["run", "--local-navigation", "--text", phrase, "--no-tap", "--decider", "local"]
    )
    cfg = cli.Config(decider="local", data_dir=str(tmp_path), runs_dir=str(tmp_path / "runs"))
    code = asyncio.run(cli._run_async(args, cfg))
    out = capsys.readouterr().out
    assert code == (0 if decide(phrase) else 1), out
    assert ("would post" in out) == bool(decide(phrase))


def test_snapshot_is_ordered_with_decoder_progress():
    async def run():
        stream = SimpleNamespace(revision=0, close=AsyncMock())

        async def feed(pcm, final=False):
            if pcm == bytes(4):
                stream.revision += 1
            return "scroll down"

        stream.feed = feed
        recording = Recording(SimpleNamespace(create_stream=lambda _: stream), 16000)
        for size, step in [(4, 1), (2, 1), (4, 2)]:
            recording.push(bytes(size))
            assert await recording.snapshot_revision() == ("scroll down", step)
        await recording.close()

    asyncio.run(run())


@pytest.mark.parametrize("advances", [True, False])
def test_early_requires_new_encoder_evidence(advances):
    async def run():
        stream = SimpleNamespace(revision=0, close=AsyncMock())

        async def feed(pcm, final=False):
            stream.revision = stream.revision + 1 if advances else 1
            return "scroll down"

        stream.feed = feed
        stt = SimpleNamespace(create_stream=lambda _: stream)

        async def chunks():
            for _ in range(5):
                yield b"\x40\x1f" * 1440, 16000
                for _ in range(12):
                    await asyncio.sleep(0)
            yield bytes(16000), 16000

        events = await VoicePipeline(stt, LocalDecider(), partial_every_s=0, early_scroll=True).run(chunks())
        assert sum(e.kind == "intent" for e in events) == int(advances)
        assert events[-1].kind == "final"

    asyncio.run(run())


def test_changed_target_cannot_post(monkeypatch):
    from freefall.act.executor import Executor
    from freefall.clock import SessionClock
    from freefall.commands import parse_line

    executor = Executor(None, SessionClock(), live=True)
    executor.target_matches = lambda: False
    post = AsyncMock()
    monkeypatch.setattr(executor, "_post_events", post)
    cmd = parse_line("press control+tab", width=300, height=200)
    result = asyncio.run(executor.execute(cmd, None))
    assert result.error == "navigation target changed"
    post.assert_not_awaited()


@pytest.mark.parametrize("cancel", [False, True])
def test_push_to_talk_never_records_after_cancel(monkeypatch, cancel):
    import sys
    import threading
    from freefall.desktop import dictate

    stopped = threading.Event()
    cancelled = threading.Event()
    if cancel:
        cancelled.set()

    class Input:
        def __init__(self, **kwargs):
            self.cb = kwargs["callback"]

        def __enter__(self):
            loop = asyncio.get_running_loop()
            self.cb(bytes(960), 480, None, None)
            loop.call_soon(stopped.set)

        def __exit__(self, *args):
            pass

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(RawInputStream=Input))
    stt = SimpleNamespace(transcribe=AsyncMock(return_value="hello"))
    result = asyncio.run(dictate(stt, stopped, cancelled, lambda _: None))
    assert result == ("" if cancel else "hello")
    assert stt.transcribe.await_count == int(not cancel)


def test_one_command_closes_microphone_before_eof():
    import threading
    from freefall.desktop import one_command

    async def run():
        closed = []
        stream = SimpleNamespace(revision=0, close=AsyncMock())

        async def feed(pcm, final=False):
            stream.revision += 1
            return "Прокрути вниз"

        stream.feed = feed
        stt = SimpleNamespace(create_stream=lambda _: stream)

        async def source():
            try:
                for _ in range(6):
                    yield b"\x40\x1f" * 1440, 16000
                    await asyncio.sleep(0.10)
                raise AssertionError("waited for final")
            finally:
                closed.append(True)

        text = await one_command(stt, threading.Event(), lambda _: None, source())
        assert text == "Прокрути вниз"
        assert closed == [True]
        stream.close.assert_awaited_once()

    asyncio.run(run())
