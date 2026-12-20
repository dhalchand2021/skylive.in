"""Every early voice/text exit closes telemetry and the task store (#2000).

The reporter's matrix: five early paths returned with 0 close calls while
the normal path closed both once. The closes after the task block only run
when the block completes, so the early returns must close too - without
changing their exit codes.
"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall import audio, cli
from freefall.audio.voice import TranscriptionFailed, VoiceDecisionFailed
from freefall.brain import RunResult
from freefall.config import Config
from freefall.decide import Answer
from freefall.tasks import TaskStore
from freefall.telemetry import Telemetry

from test_voice_local import _fake_capture

CLOSED = {"tele": 0, "tasks": 0}


class CountingTelemetry(Telemetry):
    def close(self):
        CLOSED["tele"] += 1
        super().close()


class CountingTasks(TaskStore):
    def close(self):
        CLOSED["tasks"] += 1
        super().close()


def _prepare(tmp_path, monkeypatch):
    CLOSED["tele"] = CLOSED["tasks"] = 0
    _fake_capture(monkeypatch)
    monkeypatch.setattr("freefall.telemetry.Telemetry", CountingTelemetry)
    monkeypatch.setattr("freefall.tasks.TaskStore", CountingTasks)
    cfg = Config(
        provider="fake:demo",
        decider="fake",
        stt="fake:private-transcript",
        data_dir=str(tmp_path),
        runs_dir=str(tmp_path / "runs"),
    )
    return cfg


def _run(tmp_path, monkeypatch, voice_start=None):
    cfg = _prepare(tmp_path, monkeypatch)
    if voice_start is not None:
        monkeypatch.setattr(cli, "_voice_start", voice_start)
    args = cli.build_parser().parse_args(["run", "--voice-file", str(tmp_path / "request.wav"), "--no-tap"])
    return asyncio.run(cli._run_async(args, cfg))


@pytest.mark.parametrize(
    "voice_start, code",
    [
        (AsyncMock(return_value=None), 1),  # no utterance addressed
        (
            AsyncMock(side_effect=TranscriptionFailed("speech-to-text failed")),
            3,
        ),
        (AsyncMock(side_effect=VoiceDecisionFailed()), 3),
        (AsyncMock(side_effect=OSError("no microphone")), 2),
    ],
    ids=["no-utterance", "transcription-failed", "decision-failed", "input-unavailable"],
)
def test_early_voice_exits_close_log_and_store(tmp_path, monkeypatch, voice_start, code):
    assert _run(tmp_path, monkeypatch, voice_start) == code
    assert CLOSED == {"tele": 1, "tasks": 1}, CLOSED


def test_normal_completion_still_closes_exactly_once(tmp_path, monkeypatch):
    cfg = _prepare(tmp_path, monkeypatch)
    transcribe = AsyncMock(return_value="hello there")
    monkeypatch.setattr(audio, "make_stt", lambda *args: SimpleNamespace(name="fake", transcribe=transcribe))
    decide = AsyncMock(return_value=[Answer("addressed_to_agent", "predicate", probability=1.0)])
    monkeypatch.setattr("freefall.decide.get_decider", lambda *args: SimpleNamespace(decide=decide))
    run = AsyncMock(return_value=RunResult(status="done"))
    monkeypatch.setattr("freefall.brain.Brain.run", run)
    path = tmp_path / "request.wav"
    speech = b"\x00\x20" * 4800 + bytes(19200)
    audio.write_wav(path, speech, 16_000)
    chunks = audio.wav_chunks
    monkeypatch.setattr(audio, "wav_chunks", lambda p, realtime: chunks(p, realtime=False))
    args = cli.build_parser().parse_args(["run", "--voice-file", str(path), "--no-tap"])
    assert asyncio.run(cli._run_async(args, cfg)) == 0
    assert CLOSED == {"tele": 1, "tasks": 1}, CLOSED
