"""Digit ordinals past "6th" must count, not fall through as plain words.

ORDINALS pairs each word with its digit spelling up to six ("sixth", "6th")
and then lists only the words. "7th result" is therefore not read as an
ordinal at all: it goes down the no-ordinal path, which returns the topmost
match, so the request silently picks the first row instead of the seventh.
"""

from __future__ import annotations

from freefall.live.resolve import ORDINALS, match_ax

ROWS = [{"role": "AXRow", "title": "Result", "x": 10, "y": n * 20, "w": 80, "h": 16} for n in range(1, 11)]


def _row(target: str) -> int | None:
    found = match_ax(target, ROWS)
    return None if found is None else found[0]["y"] // 20


def test_every_word_ordinal_has_its_digit_spelling() -> None:
    digits = {"first": "1st", "second": "2nd", "third": "3rd", "fourth": "4th", "fifth": "5th",
              "sixth": "6th", "seventh": "7th", "eighth": "8th", "ninth": "9th", "tenth": "10th"}
    for word, digit in digits.items():
        assert digit in ORDINALS, digit
        assert ORDINALS[digit] == ORDINALS[word], digit


def test_the_digit_ordinals_past_six_count() -> None:
    assert _row("7th result") == 7
    assert _row("8th result") == 8
    assert _row("9th result") == 9
    assert _row("10th result") == 10


def test_a_digit_ordinal_agrees_with_its_word() -> None:
    for digit, word in (("7th", "seventh"), ("8th", "eighth"), ("9th", "ninth"), ("10th", "tenth")):
        assert _row(f"{digit} result") == _row(f"{word} result"), digit


def test_the_ordinals_that_already_worked_are_unchanged() -> None:
    # The controls: these pass before the change too.
    assert _row("1st result") == 1
    assert _row("6th result") == 6
    assert _row("sixth result") == 6
    assert _row("last result") == 10
    assert _row("result") == 1


def test_an_out_of_range_ordinal_returns_nothing() -> None:
    # Ten rows, so the table's largest ordinal is the last one that can hit.
    three = ROWS[:3]
    assert match_ax("7th result", three) is None
    assert match_ax("10th result", three) is None
