"""`freefall doctor` counts the run logs the app writes, not only the CLI's.

datadir.LOG_NAME matched one shape, YYYYMMDD-HHMMSS-xxxxxx.jsonl, which is
what telemetry.py generates when nobody passes a session id. The brain behind
the app passes one (session.py:392, `session_id=self.id`), and a session id is
"s_" and 32 hex digits (session.py:265), so every log an app user has ever
written was skipped and doctor reported "0 timing log(s)" beside a folder
whose size it printed correctly.
"""

from __future__ import annotations

import uuid

from freefall.clock import SessionClock
from freefall.datadir import LOG_NAME, stores
from freefall.telemetry import Telemetry


def _runs(tmp_path, n_app: int):
    """One CLI log and `n_app` app logs, written by Telemetry itself."""
    runs = tmp_path / "runs"
    clock = SessionClock()
    Telemetry(runs, clock).close()  # cli.py:917, no session id
    for _ in range(n_app):
        Telemetry(runs, clock, session_id="s_" + uuid.uuid4().hex).close()  # session.py:392
    return runs


def _runs_line(tmp_path):
    return next(s for s in stores(tmp_path) if s.name.startswith("runs"))


def test_every_log_telemetry_writes_is_counted(tmp_path) -> None:
    runs = _runs(tmp_path, 3)
    on_disk = sorted(p.name for p in runs.iterdir())
    assert len(on_disk) == 4, on_disk
    assert all(LOG_NAME.fullmatch(name) for name in on_disk), on_disk
    assert _runs_line(tmp_path).holds == "4 timing log(s)"


def test_an_app_session_log_matches(tmp_path) -> None:
    sid = "s_" + uuid.uuid4().hex
    Telemetry(tmp_path / "runs", SessionClock(), session_id=sid).close()
    assert LOG_NAME.fullmatch(f"{sid}.jsonl")
    assert _runs_line(tmp_path).holds == "1 timing log(s)"


def test_something_else_in_the_folder_is_still_not_a_log(tmp_path) -> None:
    runs = _runs(tmp_path, 1)
    for name in ("notes.json", "s_short.jsonl", "s_" + "f" * 32 + ".txt", "20261218-143523.jsonl", "README"):
        (runs / name).write_text("x", encoding="utf-8")
        assert not LOG_NAME.fullmatch(name), name
    assert _runs_line(tmp_path).holds == "2 timing log(s)"
