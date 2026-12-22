"""`freefall doctor` must not call a healthy tasks database broken.

datadir._tasks_problem opened it through a SQLite URI built by f-string:

    sqlite3.connect(f"file:{path}?mode=ro", uri=True)

A path is not a URI. A `#` in the data folder ends the URI's path there, so
SQLite is handed a different file and doctor prints "cannot be read" for a
database that is fine. `--data-dir` takes any folder, and a folder named for
a C# project or a tracker ticket is ordinary.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from freefall.datadir import _tasks_problem

NAMES = ["plain", "C# projects", "ticket #42", "100% done", "a b", "x & y"]


@pytest.fixture
def tasks_db(tmp_path):
    def make(folder: str):
        d = tmp_path / folder
        d.mkdir()
        p = d / "tasks.sqlite"
        db = sqlite3.connect(p)
        db.execute("CREATE TABLE tasks (id INTEGER)")
        db.commit()
        db.close()
        return p

    return make


@pytest.mark.parametrize("folder", NAMES)
def test_a_healthy_database_reports_no_problem(folder, tasks_db) -> None:
    assert _tasks_problem(tasks_db(folder)) == ""


@pytest.mark.parametrize("folder", NAMES)
def test_a_broken_database_is_still_reported(folder, tasks_db) -> None:
    # The check must stay a check: a file without the table still fails,
    # whatever the folder is called.
    p = tasks_db(folder)
    db = sqlite3.connect(p)
    db.execute("DROP TABLE tasks")
    db.commit()
    db.close()
    assert "cannot be read" in _tasks_problem(p)


def test_a_missing_database_is_not_a_problem(tmp_path) -> None:
    assert _tasks_problem(tmp_path / "nothing.sqlite") == ""


def test_a_relative_folder_is_still_read(tmp_path, monkeypatch) -> None:
    # `data_dir` goes through `Path(...).expanduser()` and nothing resolves it,
    # so a relative FREEFALL_DATA_DIR reaches here as given. as_uri refuses a
    # relative path with a ValueError that no caller catches, while the
    # f-string this replaced happened to handle one.
    folder = tmp_path / "local-data"
    folder.mkdir()
    db = sqlite3.connect(folder / "tasks.sqlite")
    db.execute("CREATE TABLE tasks (id INTEGER)")
    db.commit()
    db.close()
    monkeypatch.chdir(tmp_path)
    assert _tasks_problem(Path("local-data") / "tasks.sqlite") == ""
    assert _tasks_problem(Path(".") / "local-data" / "tasks.sqlite") == ""


def test_a_percent_escape_in_the_name_opens_its_own_folder(tmp_path) -> None:
    """`team%20A` and `team A` are two real directories, and an f-string URI
    reads the first as the second.

    Suggested on the PR: the `100% done` case above exercises a percent sign
    but nothing that decodes to another existing path, so a healthy neighbour
    could mask a broken database. Here the configured folder is the broken one
    and its decoded twin is healthy, then the other way round.
    """

    def db(folder: str, healthy: bool) -> Path:
        d = tmp_path / folder
        d.mkdir()
        p = d / "tasks.sqlite"
        con = sqlite3.connect(p)
        if healthy:
            con.execute("CREATE TABLE tasks (id INTEGER)")
        else:
            con.execute("CREATE TABLE other (id INTEGER)")
        con.commit()
        con.close()
        return p

    broken, healthy = db("team%20A", healthy=False), db("team A", healthy=True)
    assert broken.parent != healthy.parent
    # The configured folder is broken: its healthy twin must not answer for it.
    assert "cannot be read" in _tasks_problem(broken)
    assert _tasks_problem(healthy) == ""


def test_a_percent_escape_in_the_name_is_not_read_from_its_twin(tmp_path) -> None:
    # The same pair with the health swapped, so neither direction can pass by
    # luck: now the configured folder is the healthy one.
    def db(folder: str, healthy: bool) -> Path:
        d = tmp_path / folder
        d.mkdir()
        p = d / "tasks.sqlite"
        con = sqlite3.connect(p)
        con.execute("CREATE TABLE tasks (id INTEGER)" if healthy else "CREATE TABLE other (id INTEGER)")
        con.commit()
        con.close()
        return p

    healthy, broken = db("team%20A", healthy=True), db("team A", healthy=False)
    assert _tasks_problem(healthy) == ""
    assert "cannot be read" in _tasks_problem(broken)


@pytest.mark.parametrize("folder", ["C# projects", "ticket #42"])
def test_the_check_writes_nothing_beside_the_folder(folder, tmp_path) -> None:
    """doctor is a diagnostic and must not create a database.

    Suggested on the PR: compare the parent directory before and after. With
    the f-string URI a `#` ends the path, so `?mode=ro` lands in the fragment
    and is ignored, and SQLite creates the truncated path instead of refusing
    it. On main `C# projects/tasks.sqlite` leaves a new empty `C` beside the
    folder, and `ticket #42` leaves a `ticket`.
    """
    d = tmp_path / folder
    d.mkdir()
    p = d / "tasks.sqlite"
    con = sqlite3.connect(p)
    con.execute("CREATE TABLE tasks (id INTEGER)")
    con.commit()
    con.close()

    before = sorted(x.relative_to(tmp_path).as_posix() for x in tmp_path.rglob("*"))
    assert _tasks_problem(p) == ""
    after = sorted(x.relative_to(tmp_path).as_posix() for x in tmp_path.rglob("*"))
    assert after == before, f"the check created {sorted(set(after) - set(before))}"
