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


def test_a_null_note_stays_on_disk_and_is_not_handed_back(tmp_path) -> None:
    """A hand-edited file can hold a note no reader will show. The file keeps
    it, because this branch stopped the write path from pruning; the caller
    must not be handed it, because what `add` returns is what gets printed."""
    path = _file(tmp_path, {"Mail": ["first", None]})
    assert AppNotes(path).add("Mail", "second") == ("Mail", ["first", "second"])
    assert _apps(path) == {"Mail": ["first", None, "second"]}
    assert AppNotes(path).all() == {"Mail": ["first", "second"]}


@pytest.mark.parametrize(
    "note",
    ["", "   ", "two\nlines", "x" * 500, 7, [], {}],
    ids=["empty", "spaces", "a newline", "too long", "a number", "a list", "a table"],
)
def test_a_note_no_reader_shows_is_kept_but_not_returned(tmp_path, note) -> None:
    """The same rule for every kind of note `_check_line` refuses."""
    path = _file(tmp_path, {"Mail": ["first", note]})
    assert AppNotes(path).add("Mail", "second") == ("Mail", ["first", "second"])
    assert _apps(path) == {"Mail": ["first", note, "second"]}


DUPLICATED = '{"version": 1, "apps": {"Mail": ["a", "b"], "Mail": ["c"]}}'


@pytest.fixture
def duplicated(tmp_path):
    """A file naming one app twice. `json.loads` keeps `["c"]` and drops
    `["a", "b"]` without a word, and the write path then saved the truncated
    table over the original, which is the loss this branch is about arriving
    by another route."""
    path = tmp_path / "app-notes.json"
    path.write_text(DUPLICATED, encoding="utf-8")
    return path


@pytest.mark.parametrize("op", ["all", "add", "remove"])
def test_a_duplicated_app_is_refused_rather_than_half_read(duplicated, op) -> None:
    before = duplicated.read_bytes()
    n = AppNotes(duplicated)
    calls = {"all": n.all, "add": lambda: n.add("Mail", "z"), "remove": lambda: n.remove("Mail")}
    with pytest.raises(AppNotesError, match="'Mail' is listed twice"):
        calls[op]()
    assert duplicated.read_bytes() == before, "the file was rewritten"


def test_the_planner_still_sees_no_notes_rather_than_an_error(duplicated) -> None:
    """`for_app` is documented as never raising, because a broken file means
    no notes rather than a failed task, and it is the prompt path. So the
    refusal reaches the person running `notes add`, where they can act on it,
    and not the turn they were in the middle of."""
    assert AppNotes(duplicated).for_app("Mail") is None


def test_both_readers_refuse_the_same_files(tmp_path) -> None:
    """The read path and the write path go through one decoder, so a file one
    of them will not take is not quietly taken by the other."""
    cases = {
        "not json at all": "{",
        "no apps table": '{"version": 1}',
        "apps is a list": '{"version": 1, "apps": []}',
        "a later version": '{"version": 2, "apps": {}}',
        "version is a string": '{"version": "1", "apps": {}}',
        "one app named twice": DUPLICATED,
        "version named twice": '{"version": 1, "version": 1, "apps": {}}',
    }
    for label, text in cases.items():
        path = tmp_path / f"{label}.json"
        path.write_text(text, encoding="utf-8")
        n = AppNotes(path)
        with pytest.raises(AppNotesError):
            n.all()
        with pytest.raises(AppNotesError):
            n.add("Mail", "x")
        with pytest.raises(AppNotesError):
            n.remove("Mail")
        assert path.read_text(encoding="utf-8") == text, label
