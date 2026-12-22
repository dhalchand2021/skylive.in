"""~/.freefall holds the brain's control socket, so it must stay private (0700)."""

import ntpath
import os
import sys

import pytest

from freefall.private_dirs import make_private_dirs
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


@pytest.fixture
def group_umask():
    # User private groups (Debian, Ubuntu, Fedora): new folders get 0775.
    old = os.umask(0o002)
    yield
    os.umask(old)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_missing_parents_are_private_too_under_a_group_umask(home, group_umask):
    # The ChatGPT provider makes ~/.freefall/chatgpt-workdir before the brain
    # ever ran: ~/.freefall itself must not come out 0775.
    workdir = make_private_dirs(home / ".freefall" / "chatgpt-workdir")
    assert workdir.is_dir()
    assert mode(home / ".freefall") == 0o700
    assert mode(workdir) == 0o700
    assert socket_path(8765) == home / ".freefall" / "control-8765.sock"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_folders_that_exist_keep_their_mode(home, group_umask):
    home.chmod(0o751)
    make_private_dirs(home / ".freefall" / "catalog")
    assert mode(home) == 0o751
    make_private_dirs(home / ".freefall" / "catalog")  # again: nothing to do


def test_a_file_in_the_way_is_an_error(home):
    (home / ".freefall").write_text("not a folder")
    with pytest.raises(FileExistsError):
        make_private_dirs(home / ".freefall")
    with pytest.raises((FileExistsError, NotADirectoryError)):
        make_private_dirs(home / ".freefall" / "catalog")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes")
def test_the_model_catalog_cache_keeps_the_data_dir_private(home, group_umask):
    from freefall.catalog import _write_cache, cache_path
    from freefall.config import Config

    path = cache_path(Config(data_dir=str(home / ".freefall")), "openrouter")
    _write_cache(path, 0.0, [])
    assert mode(home / ".freefall") == 0o700
    assert socket_path(8765) == home / ".freefall" / "control-8765.sock"
