"""The notes index belongs on the store that keeps notes: the one on disk.

TaskStore created `notes_by_task` only when path was ":memory:". That is the
store that lives for one process; the file in the data folder is the one that
accumulates notes for the life of the install, and nothing in tasks/ ever
deletes a note. So the store that needed the index was the only one without
it, and `notes(task_id)` scanned the whole table.
"""

from __future__ import annotations

import sqlite3
import time

import pytest

from freefall.tasks import SCHEMA, TaskStore

READ = "SELECT text FROM notes WHERE task_id=? ORDER BY id DESC LIMIT ?"


def _plan(store, task_id):
    return store.db.execute("EXPLAIN QUERY PLAN " + READ, (task_id, 10)).fetchall()[0][-1]


@pytest.fixture
def on_disk(tmp_path):
    store = TaskStore(tmp_path / "tasks.sqlite")
    yield store
    store.close()


def test_the_store_on_disk_uses_the_index(on_disk) -> None:
    t = on_disk.add("a task")
    assert "USING INDEX notes_by_task" in _plan(on_disk, t.id), _plan(on_disk, t.id)


def test_the_in_memory_store_still_uses_it() -> None:
    store = TaskStore()
    t = store.add("a task")
    assert "USING INDEX notes_by_task" in _plan(store, t.id), _plan(store, t.id)
    store.close()


def test_reopening_the_same_file_works(tmp_path) -> None:
    # Why the index was guarded in the first place: CREATE INDEX without
    # IF NOT EXISTS raises on the second open of a file that already has it.
    path = tmp_path / "tasks.sqlite"
    first = TaskStore(path)
    t = first.add("a task")
    first.note("kept", t.id)
    first.close()
    again = TaskStore(path)
    assert again.notes(t.id) == ["kept"]
    assert "USING INDEX notes_by_task" in _plan(again, t.id)
    again.close()


def test_the_rows_are_the_same_ones_as_before(on_disk) -> None:
    busy = on_disk.add("noisy")
    quiet = on_disk.add("quiet")
    on_disk.note("its only note", quiet.id)
    on_disk.db.executemany(
        "INSERT INTO notes (task_id, text, created) VALUES (?,?,?)",
        [(busy.id, f"note {i}", time.time()) for i in range(40)],
    )
    on_disk.db.commit()
    assert on_disk.notes(quiet.id) == ["its only note"]
    assert on_disk.notes(busy.id) == [f"note {i}" for i in range(30, 40)]
    assert on_disk.notes()[-1] == "note 39"  # the unfiltered read is untouched


def test_an_older_database_gains_the_index_on_the_first_open(tmp_path) -> None:
    """The upgrade path: a file written before this change has notes and no
    index, and opening it must add one without disturbing the notes.

    Suggested on the PR, because `test_reopening_the_same_file_works` creates
    the file through `TaskStore` and so starts from the new schema: it proves
    `IF NOT EXISTS` does not raise, and never exercises an actual upgrade.
    """
    path = tmp_path / "tasks.sqlite"
    old = sqlite3.connect(path)
    old.executescript(SCHEMA.replace("CREATE INDEX IF NOT EXISTS notes_by_task ON notes(task_id);", ""))
    assert not _indexes(old), "the fixture must start without the index"
    now = time.time()
    old.execute("INSERT INTO tasks (id, title, status, created, updated) VALUES (?,?,?,?,?)",
                (1, "a task", "done", now, now))
    for i, text in enumerate(("first", "second", "third")):
        old.execute("INSERT INTO notes (task_id, text, created) VALUES (?,?,?)", (1, text, now + i))
    old.commit()
    old.close()

    store = TaskStore(path)
    try:
        assert "notes_by_task" in _indexes(store.db), "the first open did not add the index"
        # notes() reads newest first and reverses, so this is the order a
        # caller sees: the rows are untouched.
        assert store.notes(1) == ["first", "second", "third"]
        assert "USING INDEX notes_by_task" in _plan(store, 1)
        store.note("fourth", 1)
    finally:
        store.close()

    again = TaskStore(path)
    try:
        assert again.notes(1) == ["first", "second", "third", "fourth"]
    finally:
        again.close()


def _indexes(db) -> set[str]:
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
