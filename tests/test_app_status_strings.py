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
