"""words() stemmed before the STOP filter: "this" became "thi", slipping past
the filter and prefix-matching titles like "Think" — "click this" could click
the wrong element."""

from freefall.live.resolve import match_ax, words


def test_this_is_a_stop_word_not_stemmed():
    assert words("this") == ["this"]


def test_plural_stemming_still_works():
    assert words("buttons") == ["button"]


def _cands():
    return [
        {"role": "AXButton", "title": "Save", "x": 10, "y": 10, "w": 80, "h": 30},
        {"role": "AXButton", "title": "Think", "x": 10, "y": 50, "w": 80, "h": 30},
    ]


def test_click_this_does_not_prefix_match_think():
    assert match_ax("click this", _cands()) is None


def test_this_button_resolves_like_that_button():
    this = match_ax("this button", _cands()[:1])
    that = match_ax("that button", _cands()[:1])
    assert this is not None and that is not None
    assert this[0]["title"] == that[0]["title"] == "Save"
