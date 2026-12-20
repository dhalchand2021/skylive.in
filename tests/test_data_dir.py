"""~/.freefall holds the brain's control socket, so it must stay private (0700)."""

import ntpath
import sys

import pytest

from freefall.server import socket_path
from freefall.tasks import TaskStore


def mode(path):
    return path.stat().st_mode & 0o777


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def test_task_store_creates_a_private_data_dir(home):
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    assert mode(home / ".freefall") == 0o700


def test_cli_then_brain_works_on_a_fresh_home(home):
    # Check Windows home resolution even on POSIX runners.
    assert ntpath.expanduser("~") == str(home)
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    endpoint = "control-8765.json" if sys.platform == "win32" else "control-8765.sock"
    assert socket_path(8765) == home / ".freefall" / endpoint


def test_brain_tightens_a_dir_others_could_only_read(home):
    (home / ".freefall").mkdir(mode=0o755)
    (home / ".freefall").chmod(0o755)
    socket_path(8765)
    assert mode(home / ".freefall") == 0o700


@pytest.mark.parametrize("unsafe", [0o775, 0o777, 0o757])
def test_brain_still_refuses_a_dir_others_could_write(home, unsafe):
    (home / ".freefall").mkdir()
    (home / ".freefall").chmod(unsafe)
    with pytest.raises(PermissionError):
        socket_path(8765)
    assert mode(home / ".freefall") == unsafe


def test_task_store_creates_a_private_db_and_folder(tmp_path, monkeypatch):
    """tasks.sqlite holds what the user typed: 0600 file, 0700 folder, and
    an existing wide folder is tightened (#1760)."""
    import os
    import stat

    import pytest

    from freefall.tasks import TaskStore

    monkeypatch.setattr(os, "umask", lambda *_: 0o022)  # cannot read umask back; create under default-like mode
    folder = tmp_path / "data"
    db = folder / "tasks.sqlite"
    if os.name == "nt":
        pytest.skip("POSIX modes")
    # A folder an older build left world-readable:
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    db.write_bytes(b"")  # an existing db with wide modes
    db.chmod(0o644)
    store = TaskStore(db)
    store.close() if hasattr(store, "close") else store.db.close()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert stat.S_IMODE(db.stat().st_mode) == 0o600
