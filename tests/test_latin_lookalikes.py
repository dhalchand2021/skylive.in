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


# Raised on review: ordinary prose, which is what the fold runs over all day
# and what a wrong entry in the table would quietly change. A sentence can
# only move in one direction here, since the fold adds a reading and never
# replaces one, so the thing to pin is that nothing becomes risky and nothing
# stops being understood.
ORDINARY = [
    "The quick brown fox jumps over the lazy dog.",
    "Find the search box and put the order number in it.",
    "Open the notes file and read me the first line.",
    "Scroll down until you can see the table of contents.",
    "Tell me what is on screen right now.",
    "Count how many unread messages there are.",
    "Zoom in on the chart in the top right corner.",
    "The agenda has a gap between item four and item five.",
    "Jo asked for a copy of the January figures.",
    "a",
    "",
]

# Ordinary prose that is risky on its own merits, with no lookalike in it.
# "Reply" and "Send" are risk words and were before this change, so these
# pin that the control above is measuring the fold and not measuring the
# risk list: a sentence is not expected to be safe just because it is plain.
ORDINARY_AND_RISKY = [
    "Reply to Ada about the Tuesday meeting.",
    "Send the file to the printer.",
    "Delete the draft when you are done.",
]


@pytest.mark.parametrize("text", ORDINARY, ids=[repr(s[:28]) for s in ORDINARY])
def test_an_ordinary_sentence_keeps_its_verdict(text: str) -> None:
    """The control the file was missing. Every reading of a sentence with no
    lookalike in it is the reading it had before, so the fold cannot be what
    makes one risky."""
    assert not risky(text), text
    assert readings(text) == [r.translate(_LOOKALIKES) for r in readings(text)], text
    assert text.translate(_LOOKALIKES) == text, "a plain character is being translated"


@pytest.mark.parametrize("text", ORDINARY, ids=[repr(s[:28]) for s in ORDINARY])
def test_an_ordinary_sentence_is_unchanged_by_the_table(text: str) -> None:
    """The stronger form: the table leaves every character of plain prose
    alone, so this holds whatever `readings` goes on to do with it."""
    assert text.translate(_LOOKALIKES) == text


# Text that genuinely contains these letters. A linguistics note and a
# small-capitals heading are the honest uses of the shapes, and both now read
# as their ASCII spellings. That is the price of the change and it is the
# right way round: "ʀᴇᴘʟʏ" is a Reply button far more often than it is a
# typographic flourish, and a false risk word costs one decider call while a
# missed one costs a confirmation nobody was asked for.
WITH_THE_LETTERS = [
    ("The vowel \u0251 is an open back unrounded vowel.", False),
    ("\u1d00\u0299\u1d04\u1d05\u1d07", False),
    ("\u1d05\u1d07\u029f\u1d07\u1d1b\u1d07", True),
    ("\u0299\u1d1c\u028f \u0274\u1d0f\u1d21", True),
]


@pytest.mark.parametrize("text,expected", WITH_THE_LETTERS, ids=["IPA prose", "small caps abcde", "DELETE", "BUY NOW"])
def test_text_that_really_uses_these_letters(text: str, expected: bool) -> None:
    """Named rather than hidden: a heading set in small capitals now reads as
    the word it spells, which is the whole point when the word is Delete and
    the cost when it is not."""
    assert risky(text) is expected, (text, risky(text))


@pytest.mark.parametrize("text", ORDINARY_AND_RISKY, ids=[repr(s[:22]) for s in ORDINARY_AND_RISKY])
def test_ordinary_prose_that_is_risky_stays_risky(text: str) -> None:
    """The other side of the control. These carry no lookalike at all, so
    they say the risk list still works on plain text, and they stop the test
    above from reading as "plain prose is safe", which it is not."""
    assert risky(text), text
    assert text.translate(_LOOKALIKES) == text


def test_the_table_only_maps_single_characters_to_ascii() -> None:
    """The guard on the table itself: every entry turns one non-ASCII
    character into one lowercase ASCII character, so no entry can lengthen a
    string, introduce a character of its own, or touch something that was
    already ASCII. A digit is allowed because one entry predates this change
    and is a digit shape rather than a letter one (Cyrillic ze to 3)."""
    for cp, to in _LOOKALIKES.items():
        source = chr(cp)
        assert isinstance(to, str) and len(to) == 1, (source, to)
        assert to.isascii() and to == to.lower() and (to.isalpha() or to.isdigit()), (source, to)
        assert not source.isascii(), source
