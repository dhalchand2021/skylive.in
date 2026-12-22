"""An invisible character inside an element name must not defeat the floor.

Element names are app text, and a web page can put anything in an aria-label.
decide/local.py drops "invisible characters an app (or a page) can put inside
a word: zero-width space, joiners, word joiner, BOM, soft hyphen, and the
other format marks", but the list it drops is enumerated, not the Unicode
format category, so most format characters survive normalize() and the
risky-name floor reads "De<TAG A>lete" as a name it has never seen.

The floor exists because, in its own words, "the same press on button
'Delete selected' scored 0.93, 0.70 and 0.36, and at 0.36 a report was
deleted without asking".
"""

from __future__ import annotations

import sys
import unicodedata

import pytest

from freefall.commands import parse_line
from freefall.decide.local import normalize, risky
from freefall.safety.gate import SafetyGate
from brain_host import as_brain_host

# U+E0041 TAG LATIN CAPITAL A: category Cf, renders as nothing at all.
TAG_A = "\U000e0041"
# U+1D173 MUSICAL SYMBOL BEGIN BEAM: category Cf, in the musical format block.
BEAM = "\U0001d173"


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


@pytest.mark.parametrize("mark", [TAG_A, BEAM], ids=["tag", "musical"])
@pytest.mark.parametrize("name", ["Delete", "Send", "Pay now", "Empty Trash"])
def test_floor_still_names_a_risky_button(mark, name):
    """A format character inside the name must not hide it from the floor."""
    hidden = name[:2] + mark + name[2:]
    assert risky(name), f"{name!r} is risky to begin with"
    assert risky(hidden), f"{hidden!r} slipped past risky()"
    gate = SafetyGate(decider=None, platform="macos")
    el = {"role": "AXButton", "title": hidden}
    assert gate.floor(parse_line("press return"), "", [el]), f"the floor missed {hidden!r}"


@pytest.mark.parametrize("mark", [TAG_A, BEAM], ids=["tag", "musical"])
def test_fast_path_does_not_type_into_a_hidden_password_field(mark):
    """A password field whose name carries a format character must stay off
    the fast path, which types a line with no decider call at all."""
    gate = SafetyGate(decider=None, platform="macos")
    el = {"role": "AXTextField", "id": "Pas" + mark + "sword"}
    assert not gate.fast_field(el), "a password field reached the fast path"


def test_normalize_drops_every_unicode_format_character():
    """The contract the docstring describes, checked against the category
    rather than against a list, so a Unicode update cannot quietly widen the
    hole again."""
    survivors = [
        f"U+{c:04X}"
        for c in range(sys.maxunicode + 1)
        if unicodedata.category(chr(c)) == "Cf" and normalize("a" + chr(c) + "b") != "ab"
    ]
    assert survivors == [], f"{len(survivors)} format characters survive normalize(): {survivors[:8]}"
