"""~/.freefall holds the brain's control socket, so it must stay private (0700)."""

import ntpath
import sys
from pathlib import Path

import pytest

from freefall.config import Config
from freefall.server import socket_path
from freefall.tasks import TaskStore

posix_only = pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX permission bits and uid checks are not enforced on Windows",
)


def mode(path):
    return path.stat().st_mode & 0o777


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    if sys.platform == "win32":
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.delenv("APPDATA", raising=False)
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("FREEFALL_DATA_DIR", raising=False)
    return tmp_path


@posix_only
def test_task_store_creates_a_private_data_dir(home):
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    assert mode(home / ".freefall") == 0o700


def test_cli_then_brain_works_on_a_fresh_home(home):
    assert ntpath.expanduser("~") == str(home)
    data_dir = Path(Config().data_dir)
    TaskStore(data_dir / "tasks.sqlite").close()
    suffix = "json" if sys.platform == "win32" else "sock"
    assert socket_path(8765) == data_dir / f"control-8765.{suffix}"


@posix_only
def test_brain_tightens_a_dir_others_could_only_read(home):
    (home / ".freefall").mkdir(mode=0o755)
    (home / ".freefall").chmod(0o755)
    socket_path(8765)
    assert mode(home / ".freefall") == 0o700


@pytest.mark.parametrize("unsafe", [0o775, 0o777, 0o757])
@posix_only
def test_brain_still_refuses_a_dir_others_could_write(home, unsafe):
    (home / ".freefall").mkdir()
    (home / ".freefall").chmod(unsafe)
    with pytest.raises(PermissionError):
        socket_path(8765)
    assert mode(home / ".freefall") == unsafe
