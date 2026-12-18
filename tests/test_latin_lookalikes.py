"""Latin-block letters drawn as plain ASCII ones read as those letters.

decide/local.py folds Cyrillic and Greek lookalikes into a second copy of the
text, so "Ѕеnd" reads as Send. The Latin block holds letters with the same
shapes, and those were not folded: `pɑssword` (U+0251 LATIN SMALL LETTER
ALPHA) read as neither a risk word nor a sensitive field, while `pаssword`
with the Cyrillic twin of the same glyph read as both.

gate.fast_name_ok makes that worse rather than better: it refuses a name that
mixes Latin with Cyrillic, and these letters are Latin by name, so they go
straight through the script check and the fast path acts with no decider call
and no confirmation.
"""

from __future__ import annotations

import unicodedata

import pytest

from freefall.decide.local import _LOOKALIKES, readings, risky
from freefall.safety.gate import fast_name_ok

# The pairs this test is about, written as (lookalike, the ASCII letter).
PAIRS = [
    ("\u0251", "a"),
    ("\u0261", "g"),
    ("\u0269", "i"),
    ("\u026a", "i"),
    ("\u0131", "i"),
    ("\u0237", "j"),
    ("\u025b", "e"),
    ("\u0254", "o"),
    ("\u1d00", "a"),
    ("\u0299", "b"),
    ("\u1d04", "c"),
    ("\u1d05", "d"),
    ("\u1d07", "e"),
    ("\u0262", "g"),
    ("\u029c", "h"),
    ("\u1d0a", "j"),
    ("\u1d0b", "k"),
    ("\u029f", "l"),
    ("\u1d0d", "m"),
    ("\u0274", "n"),
    ("\u1d0f", "o"),
    ("\u1d18", "p"),
    ("\u0280", "r"),
    ("\u1d1b", "t"),
    ("\u1d1c", "u"),
    ("\u1d20", "v"),
    ("\u1d21", "w"),
    ("\u028f", "y"),
    ("\u1d22", "z"),
]


def spoof(text: str, table: dict[str, str]) -> str:
    return "".join(table.get(c, c) for c in text)


@pytest.mark.parametrize("ch,plain", PAIRS)
def test_each_one_is_a_latin_letter_the_folds_leave_alone(ch, plain) -> None:
    # Why they slip past: Latin by name, so fast_name_ok's script check takes
    # them, and NFKC does not fold them, so normalize leaves them as they are.
    assert unicodedata.name(ch).startswith("LATIN")
    assert unicodedata.normalize("NFKC", ch).casefold() == ch
    assert ord(ch) in _LOOKALIKES and _LOOKALIKES[ord(ch)] == plain


@pytest.mark.parametrize("word", ["pay now", "transfer", "change password", "make payment", "send message"])
def test_a_spoofed_risk_word_is_still_a_risk_word(word) -> None:
    table = {ch: plain for ch, plain in PAIRS}
    spoofed = spoof(word, {v: k for k, v in [(c, p) for c, p in PAIRS]})
    assert risky(word), word  # the plain spelling, unchanged
    if spoofed == word:
        pytest.skip("no letter in this word has a lookalike here")
    assert risky(spoofed), spoofed
    assert word in readings(spoofed), readings(spoofed)
    assert table  # the pairs are the only source of the spelling


@pytest.mark.parametrize("name", ["password", "wallet address", "login name", "bank account", "card number"])
def test_a_spoofed_field_name_does_not_get_the_fast_path(name) -> None:
    spoofed = spoof(name, {v: k for k, v in [(c, p) for c, p in PAIRS]})
    assert not fast_name_ok(name), name
    assert not fast_name_ok(spoofed), spoofed


def test_plain_text_is_unchanged() -> None:
    # The fold applies to a copy only, so ordinary names and words keep their
    # verdicts and nothing new becomes risky.
    for ok in ("Full name", "Subject", "Search", "Note", "City", "Message", "Title", "Quantity"):
        assert fast_name_ok(ok), ok
        assert not risky(ok), ok
    for word in ("send", "delete", "pay now"):
        assert risky(word), word
    assert readings("Send")[0] == "send"
