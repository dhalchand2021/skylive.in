"""A run-log folder that cannot be used is a typed error naming the path.

`freefall run --runs-dir <a file>`, and the same path in the config, used to
end in a FileExistsError traceback: the run log is created before anything
else starts, so the user saw a Python stack instead of the mistake they made.
"""

import sys

import pytest

from freefall.cli import main
from freefall.clock import SessionClock
from freefall.telemetry import RunLogError, Telemetry


def test_a_runs_dir_that_is_a_file_names_the_path(tmp_path):
    path = tmp_path / "runs"
    path.write_text("not a folder")
    with pytest.raises(RunLogError, match=f"folder {path} is a file, not a folder"):
        Telemetry(path, SessionClock())


def test_a_runs_dir_under_a_file_names_the_path(tmp_path):
    parent = tmp_path / "runs"
    parent.write_text("not a folder")
    with pytest.raises(RunLogError, match="cannot write the run log"):
        Telemetry(parent / "session", SessionClock())


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_a_runs_dir_that_cannot_be_created_names_the_path(tmp_path):
    parent = tmp_path / "locked"
    parent.mkdir()
    parent.chmod(0o500)
    try:
        with pytest.raises(RunLogError, match="cannot write the run log"):
            Telemetry(parent / "runs", SessionClock())
    finally:
        parent.chmod(0o700)


def test_the_run_command_reports_it_without_a_traceback(tmp_path, capsys, monkeypatch):
    path = tmp_path / "runs"
    path.write_text("not a folder")
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path / "data"))
    rc = main(["run", "--text", "say hi", "--runs-dir", str(path)])
    err = capsys.readouterr().err
    assert rc == 2
    assert "error:" in err
    assert str(path) in err
    assert "Traceback" not in err


def test_a_usable_runs_dir_still_writes_the_log(tmp_path):
    tele = Telemetry(tmp_path / "runs", SessionClock())
    tele.event("line", text="hi")
    tele.close()
    assert tele.path is not None
    assert tele.path.is_file()
