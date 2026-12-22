"""~/.freefall holds the brain's control socket, so it must stay private (0700)."""

import ntpath

import pytest

from freefall.server import socket_path
from freefall.tasks import TaskStore


def mode(path):
    return path.stat().st_mode & 0o777


@pytest.fixture
def home(tmp_path, monkeypatch):
    # socket_path resolves home via config._canonical_home (passwd db,
    # never $HOME), so tests point it at tmp_path with FREEFALL_HOME.
    monkeypatch.setenv("FREEFALL_HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def test_task_store_creates_a_private_data_dir(home):
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    assert mode(home / ".freefall") == 0o700


def test_cli_then_brain_works_on_a_fresh_home(home):
    # Check Windows home resolution even on POSIX runners.
    assert ntpath.expanduser("~") == str(home)
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    # Short hashed name (AF_UNIX paths cap at ~104 bytes); the long
    # "control-<port>.sock" name only fit shallow homes.
    path = socket_path(8765)
    # Either the private ~/.freefall dir (shallow home) or the short /tmp
    # fallback (deep home) is correct; the invariant is a path that fits
    # the AF_UNIX limit, inside a 0700 directory.
    assert path.parent.name == ".freefall" or path.parent.name.startswith("ff-")
    assert path.suffix == ".sock"
    assert len(str(path).encode()) <= 104
    assert mode(path.parent) == 0o700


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
