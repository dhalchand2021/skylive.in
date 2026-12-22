"""~/.freefall holds the brain's control socket, so it must stay private (0700)."""

import ntpath
import os
import sys

import pytest

from freefall.private_fs import ensure_private_dir, make_owner_only, owner_only_umask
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


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_the_task_database_is_owner_only_in_a_fresh_folder(home):
    store = TaskStore(home / ".freefall" / "tasks.sqlite")
    store.add("Mail to the accountant")
    assert mode(home / ".freefall" / "tasks.sqlite") == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_the_task_store_tightens_a_folder_others_could_only_read(home):
    (home / ".freefall").mkdir()
    (home / ".freefall").chmod(0o755)  # made earlier under the default umask
    store = TaskStore(home / ".freefall" / "tasks.sqlite")
    store.add("Mail to the accountant")
    assert mode(home / ".freefall") == 0o700
    assert mode(home / ".freefall" / "tasks.sqlite") == 0o600
    store.done(store.active().id)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_an_older_world_readable_database_is_tightened(home):
    (home / ".freefall").mkdir(mode=0o700)
    store = TaskStore(home / ".freefall" / "tasks.sqlite")
    store.close()
    (home / ".freefall" / "tasks.sqlite").chmod(0o644)
    TaskStore(home / ".freefall" / "tasks.sqlite").close()
    assert mode(home / ".freefall" / "tasks.sqlite") == 0o600


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_the_owner_only_umask_restores_the_previous_one():
    original = os.umask(0o022)
    try:
        with owner_only_umask():
            inside = os.umask(0o022)
            os.umask(inside)
        assert inside == 0o177, "a file made inside is owner-only (0600)"
        assert os.umask(0o022) == 0o022, "the previous umask is back"
    finally:
        os.umask(original)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permission bits")
def test_the_catalog_cache_makes_the_data_folder_private(home):
    # What catalog._write_cache does with data_dir/catalog/<vendor>.json.
    cache = home / ".freefall" / "catalog" / "openrouter.json"
    ensure_private_dir(cache.parent)
    ensure_private_dir(cache.parent.parent)
    assert mode(home / ".freefall") == 0o700
    assert mode(cache.parent) == 0o700
    make_owner_only(cache)
    assert mode(cache) == 0o600
