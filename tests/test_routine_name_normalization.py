"""Equivalent Unicode spellings of a routine name resolve to the same routine.

`catalog` keys a routine by its name and `match` looks spoken text up in that
same table, but neither normalized: "Café" typed as one code point (U+00E9)
and as "e" plus a combining acute (what many keyboards and transcripts
produce) became two different routines, and both spellings could register at
once — only one of them ever matched what the user then said.
"""

from __future__ import annotations

import unicodedata

import pytest

from freefall.server.routines import catalog, match

PLAN = {"request": "go", "target": "FixtureApp", "steps": [{"action": "plan"}]}


def routine(name: str) -> dict:
    return {"name": name, "plan": dict(PLAN)}


def test_a_decomposed_spelling_matches_a_composed_name():
    composed = unicodedata.normalize("NFC", "Café")
    decomposed = unicodedata.normalize("NFD", "Café")
    assert composed != decomposed  # the two spellings this test is about
    routines = catalog({"routines": [routine(composed)]})
    assert match(routines, f"run {decomposed}") is not None


def test_equivalent_spellings_cannot_register_twice():
    composed = unicodedata.normalize("NFC", "Café")
    decomposed = unicodedata.normalize("NFD", "Café")
    data = {"routines": [routine(composed), routine(decomposed)]}
    with pytest.raises(ValueError, match="already used"):
        catalog(data)  # must refuse the duplicate instead of keeping both
