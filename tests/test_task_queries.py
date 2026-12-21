"""Task reads should skip unrelated history."""

from contextlib import closing

from freefall.tasks import TaskStore


def test_session_notes_skip_unrelated_tasks():
    with closing(TaskStore()) as store:
        first = store.add("first")
        second = store.add("second")
        store.note_for(first.id, "first")
        for i in range(2000):
            store.note_for(second.id, str(i))
        store.note_for(None, "unassigned")

        # Interrupt a full scan well before it can visit all 2,000 unrelated rows.
        store.db.set_progress_handler(lambda: 1, 1000)
        assert store.notes(first.id) == ["first"]
        assert store.notes(second.id) == [str(i) for i in range(1990, 2000)]
        assert store.notes(second.id + 1) == []
        assert store.notes(limit=3) == ["1998", "1999", "unassigned"]


def test_summary_fetches_only_unfinished_tasks_in_id_order(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        finished = store.add("finished")
        queued = store.add("waiting")
        active = store.add("current", activate=True)
        store.done(finished.id)
        fetched = []

        def record_row(cursor, row):
            fetched.append(row)
            return row

        store.db.row_factory = record_row
        assert store.summary() == f"#{queued.id} [queued] waiting\n#{active.id} [active] current"
        assert len(fetched) == 2

        store.done(queued.id)
        store.done(active.id)
        fetched.clear()
        assert store.summary() == "none"
        assert not fetched


PASTED = "Fill this form with my resume\n\nRESUME\n" + "experience " * 400


def test_summary_keeps_each_task_to_one_short_line(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        current = store.add(PASTED, activate=True)
        old = store.add("\n" + PASTED)
        wide = store.add("word " * 40)
        first, second, third = store.summary(current=PASTED).splitlines()
        assert first == f"#{current.id} [active] Fill this form with my resume..."
        assert second == f"#{old.id} [queued] Fill this form with my resume..."
        title = third.removeprefix(f"#{wide.id} [queued] ")
        assert title.startswith("word word") and title.endswith("...") and len(title) <= 80


def test_summary_shows_an_active_task_whole_when_the_prompt_has_another_text(tmp_path):
    # After `task activate` the Task line still holds the request the run began
    # with, so a cut title would hide what the active task asks for.
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        older = store.add(PASTED)
        store.add("new job", activate=True)
        assert "experience" not in store.summary(current="new job")
        store.activate(older.id)
        assert f"#{older.id} [active] {PASTED}" in store.summary(current="new job")


def test_summary_shows_the_newest_open_tasks_and_always_the_active_one(tmp_path):
    with closing(TaskStore(tmp_path / "tasks.sqlite")) as store:
        tasks = [store.add(f"task {i}") for i in range(8)]  # the first one is active
        assert store.summary(limit=3).splitlines() == [
            "(4 older open tasks not shown)",
            f"#{tasks[0].id} [active] task 0",
            *(f"#{t.id} [queued] {t.title}" for t in tasks[5:]),
        ]
        for task in tasks[:5]:
            store.done(task.id)
        assert "not shown" not in store.summary(limit=3) and len(store.summary(limit=3).splitlines()) == 3
