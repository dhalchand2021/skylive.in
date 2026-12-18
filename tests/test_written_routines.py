"""Plain-English routines: the files. No screen, model or session."""

import os
import stat

import pytest

from freefall.tasks.written import (
    MAX_INSTRUCTIONS,
    MAX_NAME,
    MAX_ROUTINES,
    MAX_VALUE,
    Written,
    WrittenError,
    WrittenStore,
    request,
)

DRAFT = Written("Check my draft", "List missing dates.\nQuote the line each belongs to.", app="TextEdit")
FOLLOW = Written("follow up", "Draft a follow-up to {client} about {day}. Greet {client}.", mode="act")


@pytest.fixture
def store(tmp_path):
    return WrittenStore.in_data_dir(tmp_path / "data")


# ------------------------------------------------------------------ format
def test_round_trip(store):
    for w in (DRAFT, FOLLOW):
        assert Written.parse(w.dump()) == w
        store.add(w)
    assert store.all() == ([DRAFT, FOLLOW], [])


def test_instructions_may_contain_separators_and_colons():
    w = Written("odd", "Title: x\n---\nmode: act")
    assert Written.parse(w.dump()) == w and w.mode == "review"


def test_windows_line_endings_and_byte_order_mark():
    assert Written.parse("﻿" + DRAFT.dump().replace("\n", "\r\n")) == DRAFT


@pytest.mark.parametrize(
    "text",
    ["Vérifie\u00a0: les dates", "می\u200cخواهم", "日付\u3000担当", "\U0001f469\u200d\U0001f4bb ok"],
    ids=["no-break space", "Persian joiner", "full-width space", "joined emoji"],
)
def test_text_in_any_language_is_plain_text(store, text):
    w = Written(text.replace(":", ""), text + " {a}", app=text)
    store.add(w)
    assert store.get(w.name) == w and text in w.fill({"a": text})


@pytest.mark.parametrize("hidden", ["\u202e", "\u2066", "\x1b", "\u2028"])
def test_hidden_control_characters_are_refused(hidden):
    """Text that could make an imported routine read differently than it runs."""
    with pytest.raises(WrittenError):
        Written("a", f"Read {hidden} this.")
    with pytest.raises(WrittenError):
        Written("a", "{b}").fill({"b": f"x{hidden}y"})


def test_defaults_to_review():
    assert Written.parse("name: a\n---\nRead this.") == Written("a", "Read this.", app="", mode="review")


@pytest.mark.parametrize(
    "text",
    [
        "name: a\nmode: drive\n---\nx",
        "name: a\nconfirm: off\n---\nx",  # an unknown setting is never ignored
        "name: a\nname: b\n---\nx",
        "name: a\n---\n  \n",
        "name:\n---\nx",
        "name: a\nx",
        "---\nx",
        "name: " + "n" * (MAX_NAME + 1) + "\n---\nx",
        "name: a\n---\n" + "x" * (MAX_INSTRUCTIONS + 1),
        "name: a\n---\nx\x00y",
        "name: a: b\n---\nx",  # a colon starts the values in "run <name>: ..."
        "name: ...\n---\nx",
    ],
)
def test_rejects_bad_mode_and_limits(text):
    with pytest.raises(WrittenError):
        Written.parse(text)


# ------------------------------------------------------------------ blanks
def test_blanks_are_unique_and_in_order():
    assert FOLLOW.blanks == ("client", "day") and DRAFT.blanks == ()
    assert Written("a", "JSON {} {Not One} {1} {ok_2}").blanks == ("ok_2",)


def test_fill_replaces_once():
    assert Written("a", "{a} {b}").fill({"a": "{b}", "b": "x"}) == "{b} x"


def test_fill_names_the_app():
    assert DRAFT.fill({}) == ("Work only in TextEdit. If it is not on screen, say so and stop.\n" + DRAFT.instructions)


def test_missing_and_unknown_blanks_are_named():
    with pytest.raises(WrittenError, match="day"):
        FOLLOW.fill({"client": "Acme"})
    with pytest.raises(WrittenError, match="color"):
        FOLLOW.fill({"client": "Acme", "day": "Monday", "color": "red"})
    for bad in ("", "  ", "two\nlines", "x" * (MAX_VALUE + 1)):
        with pytest.raises(WrittenError, match="client"):
            FOLLOW.fill({"client": bad, "day": "Monday"})


# ------------------------------------------------------------------- store
def test_names_ignore_case_spaces_and_final_period(store):
    store.add(DRAFT)
    for name in ("check my draft", "  CHECK   my Draft ", "Check my draft."):
        assert store.get(name) == DRAFT
    assert store.get("check") is None and store.get("") is None


def test_path_like_names_stay_in_folder(store, tmp_path):
    w = Written("../../x", "Read this.")
    store.add(w)
    assert store.get("../../x") == w
    assert [p.parent for p in tmp_path.rglob("*.md")] == [store.folder]
    # Names that would clean up to one filename stay two routines.
    store.add(Written("a/b", "one"))
    store.add(Written("a b", "two"))
    assert store.get("a/b").instructions == "one" and store.get("a b").instructions == "two"


def test_duplicate_name_needs_replace(store):
    store.add(DRAFT)
    newer = Written("CHECK MY DRAFT", "Shorter.")
    with pytest.raises(WrittenError, match="already"):
        store.add(newer)
    assert store.get("check my draft") == DRAFT
    store.add(newer, replace=True)
    assert store.all() == ([newer], [])


def test_remove(store):
    store.add(DRAFT)
    assert store.remove("check my draft") and not store.remove("check my draft")
    assert store.all() == ([], [])


def test_at_most_max_routines(store):
    for i in range(MAX_ROUTINES):
        store.add(Written(f"r{i}", "x"))
    with pytest.raises(WrittenError, match=str(MAX_ROUTINES)):
        store.add(Written("one more", "x"))
    store.add(Written("r0", "y"), replace=True)


def test_broken_file_is_a_warning_not_a_failure(store):
    store.add(DRAFT)
    (store.folder / "broken.md").write_text("mode: act\n---\nx", encoding="utf-8")
    (store.folder / "binary.md").write_bytes(b"\xff\xfe\x00")
    (store.folder / "copy.md").write_text(DRAFT.dump(), encoding="utf-8")
    (store.folder / "folder.md").mkdir()
    routines, warnings = store.all()
    assert routines == [DRAFT] and len(warnings) == 4
    assert any("broken.md" in w for w in warnings)
    assert store.get("check my draft") == DRAFT


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_private_permissions(store):
    store.add(DRAFT)
    assert stat.S_IMODE(store.folder.stat().st_mode) == 0o700
    assert [stat.S_IMODE(p.stat().st_mode) for p in store.folder.glob("*.md")] == [0o600]


# ----------------------------------------------------------------- request
def test_request_parses_values(store):
    store.add(DRAFT)
    store.add(FOLLOW)
    assert request(store, " RUN  check my draft. ") == (DRAFT, {})
    assert request(store, "run follow up: client=Acme = Co; Day = Monday;") == (
        FOLLOW,
        {"client": "Acme = Co", "day": "Monday"},
    )
    for mark in "!?。！？…":  # speech ends a sentence its own way
        assert request(store, f"Run check my draft{mark}") == (DRAFT, {})
    for text in ("run", "run something else", "check my draft", "please run follow up", "running follow up", ""):
        assert request(store, text) is None


def test_request_names_a_bad_value(store):
    store.add(FOLLOW)
    for text in ("run follow up: Acme", "run follow up: client=A; client=B"):
        with pytest.raises(WrittenError):
            request(store, text)
