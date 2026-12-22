"""A session log that cannot be written turns itself off instead of failing the session."""

import os
import stat

from freefall.clock import SessionClock
from freefall.telemetry import Telemetry


def test_unwritable_runs_dir_disables_the_log(tmp_path, capsys):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(stat.S_IRUSR | stat.S_IXUSR)  # read-only, like "/" for a relative "runs"
    try:
        tele = Telemetry(locked / "runs", SessionClock(), session_id="s1")
        assert not tele.enabled and tele.path is None
        tele.event("interrupt")  # no-op, no exception
        tele.close()
        assert "session log off" in capsys.readouterr().err
    finally:
        locked.chmod(stat.S_IRWXU)


def test_writable_runs_dir_still_logs(tmp_path):
    tele = Telemetry(tmp_path / "runs", SessionClock(), session_id="s2")
    tele.event("interrupt")
    tele.close()
    assert tele.path is not None and os.path.getsize(tele.path) > 0
