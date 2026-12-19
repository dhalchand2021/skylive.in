"""`notes add` and `notes remove` must not delete what the caps hide.

`_read` keeps only MAX_APPS apps and MAX_LINES notes each, because the file
can be edited by hand. `add` and `remove` wrote back what `_read` returned, so
one `notes add` erased every app and note past the caps from the file. `add`
itself refuses to cross the same caps ("remove one first"), so the write path
deleted what the API declines to create.
"""

from __future__ import annotations

import json

import pytest

from freefall.app_notes import MAX_APPS, MAX_LINES, AppNotes, AppNotesError


def _file(tmp_path, apps):
    path = tmp_path / "app-notes.json"
    path.write_text(json.dumps({"version": 1, "apps": apps}), encoding="utf-8")
    return path


def _apps(path):
    return json.loads(path.read_text(encoding="utf-8"))["apps"]


@pytest.fixture
def crowded(tmp_path):
    """A hand-edited file: more apps than MAX_APPS, one app over MAX_LINES."""
    apps = {f"App{i}": [f"note {i}"] for i in range(1, MAX_APPS + 6)}
    apps["App1"] = [f"line {j}" for j in range(MAX_LINES + 2)]
    return _file(tmp_path, apps)


def test_adding_a_note_keeps_the_apps_over_the_cap(crowded) -> None:
    before = _apps(crowded)
    AppNotes(crowded).add("App2", "a brand new note")
    after = _apps(crowded)
    assert set(before) == set(after), sorted(set(before) - set(after))
    assert after["App2"] == ["note 2", "a brand new note"]


def test_adding_a_note_keeps_the_notes_over_the_cap(crowded) -> None:
    before = _apps(crowded)["App1"]
    AppNotes(crowded).add("App2", "a brand new note")
    assert _apps(crowded)["App1"] == before


def test_removing_one_app_keeps_the_rest(crowded) -> None:
    before = _apps(crowded)
    assert AppNotes(crowded).remove("App3") == "App3"
    after = _apps(crowded)
    assert set(after) == set(before) - {"App3"}, sorted(set(before) - {"App3"} - set(after))


def test_the_caps_still_refuse_a_new_app_and_a_sixth_note(crowded) -> None:
    n = AppNotes(crowded)
    with pytest.raises(AppNotesError, match=f"at most {MAX_APPS} apps"):
        n.add("Brand New App", "x")
    with pytest.raises(AppNotesError, match=f"already has {MAX_LINES} notes"):
        n.add("App1", "one more")
    assert len(_apps(crowded)) == MAX_APPS + 5  # the refusals wrote nothing


def test_the_read_path_still_trims(crowded) -> None:
    # What the planner sees is unchanged: the caps are a read-side rule.
    n = AppNotes(crowded)
    assert len(n.all()) == MAX_APPS
    assert len(n.all()["App1"]) == MAX_LINES
    assert n.for_app(f"App{MAX_APPS + 4}") is None


def test_an_ordinary_file_round_trips(tmp_path) -> None:
    path = _file(tmp_path, {"Mail": ["a"]})
    n = AppNotes(path)
    assert n.add("mail.app", "b") == ("Mail", ["a", "b"])
    assert _apps(path) == {"Mail": ["a", "b"]}
    assert n.remove("Mail") == "Mail"
    assert not path.exists()


def test_a_malformed_entry_is_named_rather_than_crashing(tmp_path) -> None:
    path = _file(tmp_path, {"Mail": "not a list"})
    with pytest.raises(AppNotesError, match="not a list of notes"):
        AppNotes(path).add("Mail", "x")
