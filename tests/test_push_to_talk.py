"""Windows push-to-talk uses synthetic key states and audio on every host."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from freefall import audio, cli
from freefall.audio import push_to_talk as ptt
from freefall.config import Config
from freefall.decide.fake import FakeDecider

SPEECH = b"\x00\x20" * 4800


@pytest.mark.parametrize("stop", ["release", "escape", "kill"])
def test_only_release_returns_audio_and_always_closes_the_mic(monkeypatch, stop):
    held = {0x77}
    closed = []

    async def chunks(rate):
        try:
            yield SPEECH, rate
            if stop == "release":
                held.clear()
            if stop == "escape":
                held.add(0x1B)
            yield SPEECH, rate
            pytest.fail("microphone read after release or cancellation")
        finally:
            closed.append(True)

    monkeypatch.setattr(ptt, "key_down", held.__contains__)
    monkeypatch.setattr(ptt, "mic_chunks", chunks)
    cancelled = Mock(side_effect=[False, stop == "kill", stop == "kill"])
    result = asyncio.run(ptt.record(cancelled=cancelled))
    assert result == (SPEECH * 2 if stop == "release" else b"")
    assert closed == [True]


@pytest.mark.parametrize(
    "stall, limit, error",
    [
        (True, 60, "microphone stopped"),
        (True, 0.25, "Recording discarded"),  # deadline during a pending read
        (False, 0.25, "Recording discarded"),  # audio fills the buffer first
    ],
)
def test_mic_stall_or_hold_limit_discards_the_clip_and_closes(monkeypatch, stall, limit, error):
    closed = []

    async def chunks(rate):
        try:
            if stall:
                await asyncio.Event().wait()
            yield SPEECH, rate
        finally:
            closed.append(True)

    monkeypatch.setattr(ptt, "mic_chunks", chunks)
    monkeypatch.setattr(ptt, "key_down", lambda key: key == 0x77)
    monkeypatch.setattr(ptt, "MAX_SECONDS", limit)
    with pytest.raises(RuntimeError, match=error):
        asyncio.run(ptt.record())
    assert closed == [True]


@pytest.mark.parametrize("seconds", [59, 60, 61])
def test_slow_mic_is_limited_by_elapsed_time_even_on_release(monkeypatch, seconds):
    # One 30 ms chunk per second never trips the two-second stall timeout.
    elapsed = 0
    chunk = bytes(ptt.RATE * 2 * 30 // 1000)
    closed = []

    async def chunks(rate):
        nonlocal elapsed
        try:
            while elapsed < seconds:
                elapsed += 1
                await asyncio.sleep(0)
                yield chunk, rate
        finally:
            closed.append(True)

    async def run():
        monkeypatch.setattr(asyncio.get_running_loop(), "time", lambda: 100 + elapsed)
        return await ptt.record()

    monkeypatch.setattr(ptt, "key_down", lambda key: key == 0x77 and elapsed < seconds)
    monkeypatch.setattr(ptt, "mic_chunks", chunks)
    if seconds < 60:
        assert asyncio.run(run()) == chunk * seconds
    else:
        with pytest.raises(RuntimeError, match="Recording discarded"):
            asyncio.run(run())
        assert elapsed == 60
    assert closed == [True]


@pytest.mark.parametrize("event", ["f8", "keyboard", "mouse", "escape", "double-escape"])
def test_live_talk_key_with_input_monitor(monkeypatch, tmp_path, event):
    from freefall.act.interrupt import ESC_KEYCODE, UserInputMonitor
    from freefall.act.quartz import DryRunBackend
    from freefall.brain import RunResult

    from test_voice_local import _fake_capture

    _fake_capture(monkeypatch)
    monkeypatch.setattr("freefall.act.backend.make_input_backend", lambda live: DryRunBackend())
    monkeypatch.setattr("freefall.tasks.TaskStore", Mock())
    monkeypatch.setattr("freefall.telemetry.Telemetry", Mock())
    held = {0x77}
    stt = audio.FakeSTT("read")
    monitors = []

    def start(monitor):
        monitors.append(monitor)
        monitor.handle("key_down", 0x77, tagged=False)
        return monitor

    async def chunks(rate):
        monitor = monitors[0]
        monitor.handle("key_down", 0x77, tagged=False)  # F8 auto-repeat
        if event == "keyboard":
            monitor.handle("key_down", 0x41, tagged=False)
        elif event == "mouse":
            monitor.handle("mouse_down", None, tagged=False)
        elif event in ("escape", "double-escape"):
            # A short press can be over before the next microphone read.
            monitor.handle("key_down", ESC_KEYCODE, tagged=False, now=10.0)
            if event == "double-escape":
                monitor.handle("key_down", ESC_KEYCODE, tagged=False, now=10.3)
        held.clear()
        yield SPEECH, rate

    async def run(brain, task):
        await asyncio.sleep(0)
        expected = int(event in ("keyboard", "mouse"))
        assert brain.takeovers == expected
        assert brain.interrupted.is_set() == bool(expected)
        # After recording, F8 is ordinary user input again.
        monitors[0].handle("key_down", 0x77, tagged=False)
        await asyncio.sleep(0)
        assert brain.takeovers == expected + 1
        return RunResult(status="done")

    monkeypatch.setattr(UserInputMonitor, "start", start)
    monkeypatch.setattr(UserInputMonitor, "stop", lambda self: None)
    monkeypatch.setattr(ptt, "key_down", held.__contains__)
    monkeypatch.setattr(ptt, "mic_chunks", chunks)
    monkeypatch.setattr(audio, "make_stt", lambda *args: stt)
    monkeypatch.setattr("freefall.brain.Brain.run", run)
    args = cli.build_parser().parse_args(["run", "--live", "--push-to-talk", "--voice"])
    cfg = Config(provider="fake:demo", decider="fake", stt="fake:read", data_dir=str(tmp_path), runs_dir=str(tmp_path))
    code = asyncio.run(cli._run_async(args, cfg))
    cancelled = event in ("escape", "double-escape")
    assert code == (1 if cancelled else 0)
    assert stt.calls == (0 if cancelled else 1)
    assert monitors[0].killswitch.stopped == (event == "double-escape")


def test_escape_before_f8_does_not_open_mic(monkeypatch):
    monkeypatch.setattr(ptt, "key_down", lambda key: key == 0x1B)
    monkeypatch.setattr(ptt, "mic_chunks", Mock(side_effect=AssertionError))
    assert asyncio.run(ptt.record()) == b""


@pytest.mark.parametrize("silent", [True, False])
def test_cli_transcribes_once_after_release_even_with_a_pause(monkeypatch, silent):
    pcm = bytes(32000) if silent else SPEECH + bytes(32000) + SPEECH
    stt = SimpleNamespace(name="fake", transcribe=AsyncMock(return_value="read this window"))
    monkeypatch.setattr(audio, "make_stt", lambda *args: stt)
    monkeypatch.setattr(ptt, "record", AsyncMock(return_value=pcm))
    args = cli.build_parser().parse_args(["run", "--push-to-talk"])
    brain = SimpleNamespace(killswitch=SimpleNamespace(stopped=False), add_utterance=Mock())
    decider = FakeDecider()

    async def run():
        text = await asyncio.wait_for(cli._voice_start(args, Config(), decider, brain, print), 2)
        await brain._voice_task
        return text

    if silent:
        assert asyncio.run(run()) is None
        stt.transcribe.assert_not_awaited()
    else:
        assert asyncio.run(run()) == "read this window"
        stt.transcribe.assert_awaited_once_with(pcm, 16000)
        brain.add_utterance.assert_called_once_with("read this window")
        assert len(decider.calls) == 1


def test_windows_flag_selects_voice_and_defaults_to_dry_run(monkeypatch):
    monkeypatch.setattr(cli.sys, "platform", "win32")
    start = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_run_async", start)
    assert cli.main(["run", "--push-to-talk", "--provider", "fake:demo", "--stt", "fake:test"]) == 0
    request, cfg = start.await_args.args
    assert request.voice and request.push_to_talk and cfg.dry_run


@pytest.mark.parametrize("other", [["--text", "hi"], ["--voice-file", "input.wav"]])
def test_conflicting_inputs_stop_before_session_setup(monkeypatch, other):
    monkeypatch.setattr(cli.sys, "platform", "win32")
    start = AsyncMock()
    monkeypatch.setattr(cli, "_run_async", start)
    assert cli.main(["run", "--push-to-talk", *other]) == 2
    start.assert_not_awaited()
