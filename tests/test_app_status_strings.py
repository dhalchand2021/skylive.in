"""readiness.json is a file on disk, so its strings are checked before use.

read_status already checks the type of four fields. It does not check what is
in them, and report() formats app_path, microphone and talk_shortcut_problem
straight into the table `freefall doctor` prints.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from freefall.app_status import read_status, report

GOOD = {
    "version": 1,
    "checked_at": "2026-12-18T00:00:00Z",
    "screen_recording": True,
    "accessibility": True,
    "microphone": "allowed",
}


def write(tmp_path: Path, **over) -> Path:
    p = tmp_path / "readiness.json"
    p.write_text(json.dumps({**GOOD, **over}), encoding="utf-8")
    return p


def lines_for(tmp_path: Path, **over) -> list[str]:
    status = read_status(write(tmp_path, **over))
    if status is None:
        return []
    out, _ = report(status, None, now=time.time())
    return out


# Which field is unreadable decides whether there is a record at all.
# `microphone` is one of the four `read_status` requires, so a value that is
# not one printable line leaves the record with a field it must have and
# cannot use: there is nothing to report and `read_status` returns None.
# `app_path` and `talk_shortcut_problem` are not required, so only their own
# value is lost and every row must still be there. Keeping the two apart is
# what stops a test asserting over an empty list (reported on the PR).
DROPS_THE_RECORD = "microphone"
KEEPS_THE_RECORD = ["app_path", "talk_shortcut_problem"]

NOT_ONE_LINE = [
    "DENIED\n  Accessibility     ok",
    "allowed\r  Screen Recording  ok",
    "allowed\x00",
    "   ",
    "",
    "x" * 5000,
    "ok\u2028more",
]
NOT_ONE_LINE_IDS = ["a newline", "a return", "a null", "spaces", "empty", "too long", "a line separator"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("microphone", "DENIED\n  Accessibility     ok"),
        ("microphone", "allowed\r  Screen Recording  ok"),
        ("app_path", "/Applications/Freefall.app\nEverything is fine."),
        ("app_path", "/Applications/Freefall.app\rok"),
        ("talk_shortcut_problem", "none\n  Accessibility     ok"),
    ],
)
def test_no_field_can_add_a_row(tmp_path: Path, field: str, value: object) -> None:
    out = lines_for(tmp_path, **{field: value})
    # One header plus exactly four rows, whatever the file said.
    assert len(out) <= 5, "\n".join(out)
    for line in out:
        assert "\n" not in line and "\r" not in line


def test_a_forged_file_cannot_claim_a_permission_it_does_not_have(tmp_path: Path) -> None:
    out = lines_for(
        tmp_path,
        screen_recording=False,
        accessibility=False,
        microphone="DENIED\n  Screen Recording  ok\n  Accessibility     ok",
    )
    joined = "\n".join(out)
    assert "Screen Recording  ok" not in joined
    assert "Accessibility     ok" not in joined


def test_a_non_string_problem_is_reported_but_not_printed_raw(tmp_path: Path) -> None:
    out = lines_for(tmp_path, talk_shortcut_problem={"a": 1})
    assert not any("{" in line for line in out), "\n".join(out)
    # It must not read as ok: the app said something was wrong.
    assert "NOT WORKING" in out[4]


def test_an_overlong_value_is_not_printed_whole(tmp_path: Path) -> None:
    out = lines_for(tmp_path, microphone="x" * 5000)
    assert all(len(line) < 400 for line in out)


# The control: an ordinary file still reads and prints exactly as before.
def test_an_ordinary_file_is_unchanged(tmp_path: Path) -> None:
    out = lines_for(tmp_path, app_path="/Applications/Freefall.app", talk_shortcut_problem=None)
    assert out[1].strip() == "Screen Recording  ok"
    assert out[2].strip() == "Accessibility     ok"
    assert out[3].strip() == "Microphone        ok"
    assert out[4].strip() == "Talk shortcut     ok"
    assert "/Applications/Freefall.app" in out[0]


@pytest.mark.parametrize("word", ["allowed", "not-asked", "denied", "restricted"])
def test_every_known_microphone_word_still_works(tmp_path: Path, word: str) -> None:
    out = lines_for(tmp_path, microphone=word)
    assert len(out) == 5 and out[3].strip().startswith("Microphone")


def test_an_unknown_microphone_word_is_still_shown(tmp_path: Path) -> None:
    # MIC_WORDS.get falls through to the raw value on purpose, for a word a
    # newer app writes. That must keep working.
    out = lines_for(tmp_path, microphone="provisional")
    assert "provisional" in out[3]


# ------------------------------------------------------- the microphone row


@pytest.mark.parametrize("value", NOT_ONE_LINE, ids=NOT_ONE_LINE_IDS)
def test_an_unreadable_microphone_leaves_no_record(tmp_path: Path, value: str) -> None:
    """What `read_status` does, stated rather than assumed. The cases above
    asserted `len(out) <= 5` over a list that was empty, so they passed
    without looking at any output at all."""
    assert read_status(write(tmp_path, microphone=value)) is None
    assert lines_for(tmp_path, microphone=value) == []


@pytest.mark.parametrize("value", NOT_ONE_LINE, ids=NOT_ONE_LINE_IDS)
def test_an_unreadable_microphone_shows_the_missing_record_message(tmp_path: Path, value: str) -> None:
    """And what `freefall doctor` then displays, which is the question the
    tests above never reached. With the app installed the user is told to
    open it once, which is the right instruction: the file it wrote cannot be
    read, so there is no recorded check to show."""
    status = read_status(write(tmp_path, microphone=value))
    app = Path("/Applications/Freefall.app")

    out, fixes = report(status, app, now=time.time())
    assert out == [f"Freefall.app at {app}: no check recorded yet."]
    assert len(fixes) == 1 and "open -a Freefall" in fixes[0]

    out, fixes = report(status, None, now=time.time())
    assert out == ["Freefall.app: not found in /Applications or ~/Applications (CLI only)."]
    assert fixes == []


def test_the_missing_record_message_cannot_be_forged_through_the_path(tmp_path: Path) -> None:
    """The fallback prints the path it was handed, so that path is the one
    string in the message a file does not control. It comes from
    `installed_app`, not from the record, which is why it is interpolated
    without `one_line`: there is no record to read it from."""
    status = read_status(write(tmp_path, microphone="bad\nvalue", app_path="/evil\n  Microphone  ok"))
    assert status is None
    app = Path("/Applications/Freefall.app")
    out, _ = report(status, app, now=time.time())
    assert out == [f"Freefall.app at {app}: no check recorded yet."]
    assert not any("Microphone" in line for line in out)


# ------------------------------------------- the rows that survive their field


@pytest.mark.parametrize("field", KEEPS_THE_RECORD)
@pytest.mark.parametrize("value", NOT_ONE_LINE, ids=NOT_ONE_LINE_IDS)
def test_an_unusable_path_or_problem_still_prints_every_row(tmp_path: Path, field: str, value: str) -> None:
    """Required rather than allowed, which is the review's other half: when
    only the path or the shortcut description is unusable, the table must be
    whole, not merely no longer than whole. Five lines, the header and four
    rows, each one exactly what the good fields say."""
    out = lines_for(tmp_path, **{field: value})
    assert len(out) == 5, "\n".join(out)
    assert out[0].startswith("Freefall.app's own permissions (recorded by the app ")
    assert out[1].strip() == "Screen Recording  ok"
    assert out[2].strip() == "Accessibility     ok"
    assert out[3].strip() == "Microphone        ok"
    for line in out:
        assert "\n" not in line and "\r" not in line and "\x00" not in line


@pytest.mark.parametrize("value", NOT_ONE_LINE, ids=NOT_ONE_LINE_IDS)
def test_an_unusable_path_falls_back_to_the_app_it_was_given(tmp_path: Path, value: str) -> None:
    """The path row specifically: the value is dropped, so the header names
    the app `installed_app` found, or the plain name when there is none."""
    status = read_status(write(tmp_path, app_path=value))
    assert status is not None
    app = Path("/Applications/Freefall.app")
    out, _ = report(status, app, now=time.time())
    assert out[0].endswith(f"{app}):"), out[0]
    out, _ = report(status, None, now=time.time())
    assert out[0].endswith("Freefall.app):"), out[0]


@pytest.mark.parametrize("value", NOT_ONE_LINE, ids=NOT_ONE_LINE_IDS)
def test_an_unusable_problem_still_reads_as_not_working(tmp_path: Path, value: str) -> None:
    """The shortcut row specifically, and the one row where dropping the
    value must not drop the meaning. The app wrote something, so the key does
    not work, and "ok" would be the one wrong answer. Empty and whitespace
    is the exception: an empty string is the app saying there is no problem,
    not a problem that cannot be read, and `report` already words that row as
    ok, so it keeps the answer it has on `main`. Whitespace is a problem on
    `main` too (it prints "NOT WORKING:    "), so it keeps that answer and
    gains a description."""
    out = lines_for(tmp_path, talk_shortcut_problem=value)
    assert len(out) == 5, "\n".join(out)
    if value:
        assert out[4].strip().startswith("Talk shortcut     NOT WORKING:"), out[4]
        assert "did not describe" in out[4], out[4]
    else:
        assert out[4].strip() == "Talk shortcut     ok", out[4]


@pytest.mark.parametrize("value", [None, False, 0, ""], ids=["null", "false", "zero", "empty"])
def test_a_falsy_problem_still_reads_as_ok(tmp_path: Path, value: object) -> None:
    """The control for that exception, and the regression it guards. An
    earlier form of this fix read `talk is not None and talk is not False`,
    which let `""` and `0` through and replaced them with a description, so a
    file saying there was no problem started reporting one. `main` words all
    four as ok and so does this."""
    out = lines_for(tmp_path, talk_shortcut_problem=value)
    assert out[4].strip() == "Talk shortcut     ok", out[4]
