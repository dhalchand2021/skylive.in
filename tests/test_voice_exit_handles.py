"""A CLI voice run releases its real log and SQLite connection before returning (#2000)."""

import asyncio
import sqlite3
from contextlib import ExitStack

import pytest

from freefall import cli
from freefall.audio.voice import TranscriptionFailed, VoiceDecisionFailed
from freefall.config import Config
from freefall.providers.fake import FakeProvider
from test_voice_local import _fake_capture


def _closed(log, db):
    try:
        db.execute("SELECT 1")
    except sqlite3.ProgrammingError as exc:
        if "closed" not in str(exc):
            raise
        return log.closed, True
    return log.closed, False


@pytest.mark.parametrize(
    "response, code",
    [
        pytest.param(None, 1, id="not-addressed"),
        pytest.param("", 2, id="empty-request"),
        pytest.param(TranscriptionFailed("offline"), 3, id="transcription-failed"),
        pytest.param(VoiceDecisionFailed(), 3, id="decision-failed"),
        pytest.param(RuntimeError("input unavailable"), 2, id="input-unavailable"),
        pytest.param("Finish the fixture", 0, id="completed"),
    ],
)
def test_voice_run_closes_both_handles_at_return(tmp_path, monkeypatch, capsys, response, code):
    _fake_capture(monkeypatch)
    monkeypatch.setattr("freefall.act.ax.element_chain", lambda *_: [])
    planner = FakeProvider(script='done "finished"\n')
    monkeypatch.setattr("freefall.providers.get_provider", lambda *_: planner)
    cfg = Config(
        provider="fake",
        decider="fake",
        stt="fake:fixture",
        data_dir=str(tmp_path),
        runs_dir=str(tmp_path / "runs"),
    )
    args = cli.build_parser().parse_args(["run", "--voice-file", "fixture.wav", "--no-tap", "--quiet"])

    async def run():
        opened = []

        async def voice_start(args, cfg, decider, brain, out):
            # Retain the handles themselves, even if close drops the owner's reference.
            log, db = brain.telemetry._fh, brain.tasks.db
            cleanup.callback(db.close)
            cleanup.callback(log.close)
            opened.append((log, db, _closed(log, db)))
            if isinstance(response, Exception):
                raise response
            brain._voice_task = None  # No audio worker in this fixture.
            return response

        monkeypatch.setattr(cli, "_voice_start", voice_start)
        with ExitStack() as cleanup:
            assert await cli._run_async(args, cfg) == code
            assert len(planner.calls) == (1 if code == 0 else 0)
            if code == 0:  # A dry run can also exit 0 after an unverified result.
                assert "result: done" in capsys.readouterr().out
            ((log, db, before),) = opened
            assert before == (False, False)
            assert _closed(log, db) == (True, True)
            cleanup.pop_all()  # Only clean up leaked handles if an assertion failed.

    asyncio.run(run())
