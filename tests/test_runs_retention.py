"""A folder that grows one log per session must not grow for ever.

Session logs are diagnostic history: the newest are the ones anyone reads, and
`freefall replay` takes one at a time. The newest telemetry.KEEP_RUNS are kept and older
ones go when a new log starts, and nothing else in the folder is touched, even
when a user pointed runs_dir at a folder that holds other things.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from freefall import telemetry
from freefall.clock import SessionClock
from freefall.telemetry import Telemetry


def logs(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.suffix == ".jsonl")


def old_log(folder: Path, stamp: int) -> Path:
    path = folder / f"20260101-0000{stamp:02d}-abcdef.jsonl"
    path.write_text('{"t": 0, "type": "start"}\n', encoding="utf-8")
    os.utime(path, (stamp, stamp))
    return path


def test_older_logs_are_removed_and_the_newest_are_kept(tmp_path):
    for stamp in range(telemetry.KEEP_RUNS + 10):
        old_log(tmp_path, stamp)
    before = logs(tmp_path)

    Telemetry(tmp_path, SessionClock(), session_id="20260101-120000-ffffff")

    after = logs(tmp_path)
    assert len(after) == telemetry.KEEP_RUNS
    assert "20260101-120000-ffffff.jsonl" in after, "the log this run just opened always survives"
    removed = [name for name in before if name not in after]
    assert len(removed) == len(before) + 1 - telemetry.KEEP_RUNS, "the new log is one of the ones kept"
    assert removed == before[: len(removed)], "the oldest go first"
    assert sorted(after)[-telemetry.KEEP_RUNS :] == after


def test_a_reopened_session_keeps_the_log_it_is_writing(tmp_path):
    """Reopening an old session must not delete the file that session has open.

    The log is the oldest by mtime, and every other log has the same time, so a
    tie broken by name puts it first in line for removal. It has to stay: the
    session writes into it and `freefall replay` reads it by name."""
    existing = old_log(tmp_path, 0)
    for stamp in range(1, telemetry.KEEP_RUNS + 1):
        old_log(tmp_path, stamp)
    for path in tmp_path.iterdir():
        os.utime(path, (500, 500))

    log = Telemetry(tmp_path, SessionClock(), session_id="20260101-000000-abcdef")
    log.event("start")

    assert existing.exists(), "the log this session is writing is never removed"
    assert json.loads(existing.read_text(encoding="utf-8").splitlines()[-1])["type"] == "start"
    assert len(logs(tmp_path)) == telemetry.KEEP_RUNS, "it takes one of the kept slots, it does not add one"


def test_a_log_another_process_is_writing_is_best_effort(tmp_path):
    """The protection is per process, and that is documented as best effort.

    A log another process holds open can be the oldest one, so it can be
    removed while that process is still writing into it. What must hold is that
    the writer keeps writing: its descriptor grows and nothing raises. Windows
    cannot remove a file another process holds open, so there the name stays.
    """
    first = Telemetry(tmp_path, SessionClock(), session_id="20260101-000000-aaaaaa")
    first.event("before")
    os.utime(first.path, (1000000000, 1000000000))  # the oldest, and no tie

    child = """
import sys
from freefall.clock import SessionClock
from freefall.telemetry import Telemetry

for i in range(50):
    log = Telemetry(sys.argv[1], SessionClock(), session_id=f"20260102-0000{i:02d}-bbbbbb")
    log.event("start")
    log.close()
"""
    subprocess.run([sys.executable, "-c", child, str(tmp_path)], check=True, capture_output=True, timeout=120)

    size_before = os.fstat(first._fh.fileno()).st_size
    first.event("after")
    assert os.fstat(first._fh.fileno()).st_size > size_before, "the writer keeps writing into the file it holds"
    if sys.platform == "win32":
        assert first.path.exists(), "Windows cannot remove a file another process holds open"
    assert len(logs(tmp_path)) <= telemetry.KEEP_RUNS + 1, "the folder stays bounded either way"


def test_a_folder_below_the_limit_is_untouched(tmp_path):
    kept = [old_log(tmp_path, stamp) for stamp in range(3)]
    assert telemetry.prune_runs(tmp_path) == []
    assert all(path.exists() for path in kept)


def test_only_the_logs_this_module_named_are_removed(tmp_path):
    for stamp in range(telemetry.KEEP_RUNS + 2):
        old_log(tmp_path, stamp)
    (tmp_path / "notes.txt").write_text("keep me")
    (tmp_path / "20260101-000000-abcdef.jsonl.bak").write_text("keep me too")
    (tmp_path / "control-1.json").write_text("{}")
    (tmp_path / "sessions").mkdir()

    Telemetry(tmp_path, SessionClock(), session_id="20260101-120000-eeeeee")

    assert (tmp_path / "notes.txt").exists()
    assert (tmp_path / "20260101-000000-abcdef.jsonl.bak").exists()
    assert (tmp_path / "control-1.json").exists()
    assert (tmp_path / "sessions").is_dir()


def test_a_log_that_cannot_be_removed_does_not_break_the_run(tmp_path, monkeypatch):
    for stamp in range(telemetry.KEEP_RUNS + 3):
        old_log(tmp_path, stamp)
    real_unlink = Path.unlink

    def stubborn(self, *args, **kwargs):
        if self.name.endswith("000000-abcdef.jsonl"):
            raise PermissionError(13, "Permission denied")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", stubborn)
    log = Telemetry(tmp_path, SessionClock(), session_id="20260101-120000-dddddd")
    log.event("start")

    assert (tmp_path / "20260101-120000-dddddd.jsonl").read_text().strip()
    assert (tmp_path / "20260101-000000-abcdef.jsonl").exists(), "a log it cannot remove stays"
    assert len(logs(tmp_path)) <= telemetry.KEEP_RUNS + 2


def test_a_runs_folder_that_does_not_exist_is_not_an_error(tmp_path):
    assert telemetry.prune_runs(tmp_path / "missing") == []


def test_a_disabled_log_prunes_nothing(tmp_path):
    for stamp in range(telemetry.KEEP_RUNS + 2):
        old_log(tmp_path, stamp)
    Telemetry(tmp_path, SessionClock(), enabled=False)
    assert len(logs(tmp_path)) == telemetry.KEEP_RUNS + 2


def test_the_rule_is_written_down():
    assert telemetry.KEEP_RUNS >= 1
    assert "telemetry.KEEP_RUNS" in (telemetry.__doc__ or "") or "newest" in (telemetry.__doc__ or "")
