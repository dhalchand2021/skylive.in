"""~/.freefall holds the brain's control socket, so it must stay private (0700)."""

import ntpath
import sys
from pathlib import Path

import pytest

from freefall import catalog
from freefall.config import Config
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


def test_task_store_database_is_owner_only(home):
    db = home / ".freefall" / "tasks.sqlite"
    store = TaskStore(db)
    store.db.execute("BEGIN")
    store.db.execute("INSERT INTO notes (task_id, text, created) VALUES (1, 'typed text', 0)")
    journal = db.with_name("tasks.sqlite-journal")
    assert journal.exists() and mode(journal) == 0o600  # SQLite copies the database's mode
    store.db.rollback()
    store.close()
    assert mode(db) == 0o600


def test_task_store_tightens_an_existing_data_dir_and_database(home):
    data = home / ".freefall"
    data.mkdir()
    data.chmod(0o755)
    db = data / "tasks.sqlite"
    TaskStore(db).close()
    db.chmod(0o644)
    store = TaskStore(db)
    store.add("still here")
    assert [t.title for t in store.list()] == ["still here"]
    store.close()
    assert mode(data) == 0o700
    assert mode(db) == 0o600


def test_task_store_leaves_a_dir_others_could_write(home):
    data = home / ".freefall"
    data.mkdir()
    data.chmod(0o775)
    TaskStore(data / "tasks.sqlite").close()
    assert mode(data) == 0o775  # serve refuses it; tightening would hide what was planted


def test_a_data_dir_the_user_chose_keeps_its_mode(home, monkeypatch):
    chosen = home / "work"
    chosen.mkdir()
    chosen.chmod(0o755)
    monkeypatch.chdir(chosen)
    TaskStore(Path("tasks.sqlite")).close()  # data_dir = "."
    assert mode(chosen) == 0o755
    assert mode(chosen / "tasks.sqlite") == 0o600


def test_catalog_cache_makes_a_private_data_dir(home):
    cfg = Config(data_dir=str(home / ".freefall"))
    path = catalog.cache_path(cfg, "openrouter")
    catalog._write_cache(path, 0.0, [])
    assert mode(home / ".freefall") == 0o700
    assert mode(path.parent) == 0o700
