import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest

from freefall.tasks import TaskStore


@pytest.mark.parametrize("kind", ["task_add", "task_activate", "task_done"])
def test_task_change_rolls_back_if_history_insert_fails(tmp_path, kind):
    path = tmp_path / "tasks.sqlite"
    with closing(TaskStore(path, session="test")) as store, closing(TaskStore(path)) as reader:
        first = store.add("first")
        second = store.add("second")
        before = reader.list()
        store.db.execute(f"""
            CREATE TRIGGER reject_history BEFORE INSERT ON history
            WHEN NEW.kind = '{kind}'
            BEGIN
                SELECT RAISE(ABORT, 'history failure');
            END
        """)

        with pytest.raises(sqlite3.IntegrityError, match="history failure"):
            if kind == "task_add":
                store.add("third", activate=True)
            elif kind == "task_activate":
                store.activate(second.id)
            else:
                store.done(first.id)

        assert store.list() == reader.list() == before
        assert not store.db.in_transaction

        store.db.execute("DROP TRIGGER reject_history")
        if kind == "task_add":
            task = store.add("third", activate=True)
        elif kind == "task_activate":
            task = store.activate(second.id)
        else:
            task = store.done(first.id)

        assert reader.get(task.id) == task
        assert reader.db.execute("SELECT task_id, session, kind FROM history ORDER BY id DESC LIMIT 1").fetchone() == (
            task.id,
            "test",
            kind,
        )


def test_concurrent_add_returns_the_status_written_to_disk(tmp_path):
    path = tmp_path / "tasks.sqlite"
    first_has_read = Event()
    second_is_beginning = Event()

    class PausedStore(TaskStore):
        def active(self):
            task = super().active()
            first_has_read.set()
            assert second_is_beginning.wait(5), "the second writer did not begin its transaction"
            return task

    def add_first():
        with closing(PausedStore(path)) as store:
            return store.add("first")

    def on_second_statement(statement):
        if statement.startswith("BEGIN"):
            second_is_beginning.set()

    with closing(TaskStore(path)) as second_store, ThreadPoolExecutor(max_workers=1) as worker:
        second_store.db.set_trace_callback(on_second_statement)
        pending_first = worker.submit(add_first)
        try:
            assert first_has_read.wait(5), "the first writer did not check for an active task"
            second = second_store.add("second")
        finally:
            second_is_beginning.set()
        first = pending_first.result(timeout=5)

    assert (first.status, second.status) == ("active", "queued")
    with closing(TaskStore(path)) as reader:
        assert reader.list() == [first, second]
        assert reader.db.execute("SELECT task_id, kind FROM history ORDER BY id").fetchall() == [
            (first.id, "task_add"),
            (second.id, "task_add"),
        ]
