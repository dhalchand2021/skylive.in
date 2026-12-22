"""The task store's history table is bounded.

Every task writes rows to `history` (task_add, task_activate, task_done) and
nothing reads them back: there is no SELECT against the table in src, and
neither the Swift app nor the Rust clients open tasks.sqlite. So the table grew
for as long as the file lived. It now keeps the newest HISTORY_ROWS rows, pruned
in the same commit as the write: the table stops growing, rows below the cap
are untouched, and the tasks and notes tables are not touched at all.
"""

import sqlite3
from contextlib import closing

import pytest

from freefall.tasks import HISTORY_ROWS, TaskStore


def count(store) -> int:
    return store.db.execute("SELECT COUNT(*) FROM history").fetchone()[0]


def texts(store) -> list[str]:
    return [r[0] for r in store.db.execute("SELECT text FROM history ORDER BY id")]


def test_the_history_table_stops_growing_at_the_cap():
    with closing(TaskStore()) as store:
        for i in range(HISTORY_ROWS + 5):
            store.log("task_add", str(i))
        assert count(store) == HISTORY_ROWS
        # The newest rows survive, the oldest are gone.
        assert texts(store)[-1] == str(HISTORY_ROWS + 4)
        assert texts(store)[0] == str(5)


def test_rows_below_the_cap_are_never_deleted(tmp_path, monkeypatch):
    monkeypatch.setattr("freefall.tasks.HISTORY_ROWS", 10)
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        for i in range(4):
            store.log("task_add", str(i))
        assert texts(store) == ["0", "1", "2", "3"]
        for i in range(4, 25):
            store.log("task_add", str(i))
        assert count(store) == 10 and texts(store) == [str(i) for i in range(15, 25)]


def test_pruning_leaves_tasks_and_notes_alone(tmp_path, monkeypatch):
    monkeypatch.setattr("freefall.tasks.HISTORY_ROWS", 4)
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        first = store.add("first")
        store.note_for(first.id, "keep me")
        for i in range(20):
            store.log("task_done", str(i), first.id)
        assert count(store) == 4
        assert store.get(first.id).title == "first"
        assert store.notes(first.id) == ["keep me"]


def test_the_cap_survives_a_reopen(tmp_path, monkeypatch):
    """The bound is the table's, not the process's: a store opened on an
    oversized file trims it on its first write."""
    monkeypatch.setattr("freefall.tasks.HISTORY_ROWS", 3)
    path = tmp_path / "tasks.sqlite"
    with closing(TaskStore(path)) as store:
        for i in range(8):
            store.log("task_add", str(i))
        assert count(store) == 3
    with closing(TaskStore(path)) as store:
        assert count(store) == 3 and texts(store) == ["5", "6", "7"]
        store.log("task_add", "8")
        assert texts(store) == ["6", "7", "8"]


def test_an_install_seeded_under_a_larger_cap_trims_on_its_first_write(tmp_path, monkeypatch):
    """The upgrade case: rows were written while the cap was larger, the new
    build opens the same file with the smaller cap, and the first write brings
    the table down to it without touching tasks or notes."""
    path = tmp_path / "tasks.sqlite"
    monkeypatch.setattr("freefall.tasks.HISTORY_ROWS", 100)
    with closing(TaskStore(path)) as store:
        first = store.add("book the flight")
        second = store.add("send the report")
        store.note_for(first.id, "seat 12A")
        store.note_for(second.id, "before 6pm")
        for i in range(120):
            store.log("task_done", f"row {i}", first.id)
        assert count(store) == 100

    monkeypatch.setattr("freefall.tasks.HISTORY_ROWS", 5)
    with closing(TaskStore(path)) as store:
        assert count(store) == 100, "opening the file does not rewrite it"
        store.log("task_activate", "one more", second.id)

        assert count(store) == 5
        assert texts(store) == ["row 116", "row 117", "row 118", "row 119", "one more"]
        assert store.get(first.id).title == "book the flight"
        assert store.get(second.id).title == "send the report"
        assert store.notes(first.id) == ["seat 12A"]
        assert store.notes(second.id) == ["before 6pm"]


def test_a_row_with_no_task_still_counts(tmp_path):
    """`log` is also used without a task id; those rows are pruned the same way."""
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        store.log("session", "started")
        assert count(store) == 1


def test_a_prune_that_fails_takes_its_row_with_it(tmp_path, monkeypatch):
    """The insert and the prune are one transaction, so a store that cannot
    prune keeps neither the row it was pruning for nor an open transaction the
    next write would commit."""
    monkeypatch.setattr("freefall.tasks.HISTORY_ROWS", 1)
    path = tmp_path / "tasks.sqlite"
    with closing(TaskStore(path)) as store:
        store.log("task_done", "old")
        store.db.execute(
            "CREATE TEMP TRIGGER fail_prune BEFORE DELETE ON history BEGIN SELECT RAISE(ABORT, 'prune failed'); END"
        )
        with pytest.raises(sqlite3.IntegrityError, match="prune failed"):
            store.log("task_done", "failed")
        assert store.db.in_transaction is False
        store.note_for(None, "independent")
        assert texts(store) == ["old"]
    with closing(TaskStore(path)) as store:
        assert texts(store) == ["old"]
