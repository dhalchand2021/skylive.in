"""The instant path keeps "+" as a key name instead of reading it as a separator."""

from freefall.act.keys import parse_combo
from freefall.instant import match, plan


def _keys(text: str) -> tuple[str, ...] | None:
    intent = match(text)
    return None if intent is None else intent.keys


def test_a_trailing_plus_is_the_plus_key() -> None:
    # This is how a person writes zoom in, and parse_combo already agrees.
    assert parse_combo("cmd++") == ["cmd", "+"]
    assert _keys("press cmd +") == ("cmd", "+")
    assert _keys("press cmd++") == ("cmd", "+")
    assert _keys("press ctrl +") == ("control", "+")
    assert _keys("press ctrl++") == ("control", "+")


def test_the_plus_key_reaches_the_posted_command() -> None:
    intent = match("press cmd +")
    assert intent is not None
    assert plan(intent, 1920, 1080) == ["press cmd++"]


def test_no_chord_collapses_to_a_lone_modifier() -> None:
    # A bare modifier is never what "press cmd +" asked for: on Windows cmd is
    # the Windows key and a lone press opens the Start menu.
    for text in ("press cmd +", "press cmd++", "press ctrl +", "press command +"):
        keys = _keys(text)
        assert keys is None or len(keys) > 1, text


def test_a_plus_between_two_keys_still_separates_them() -> None:
    assert _keys("press cmd + shift + t") == ("cmd", "shift", "t")
    assert _keys("press cmd+shift+t") == ("cmd", "shift", "t")
    assert _keys("press cmd shift t") == ("cmd", "shift", "t")


def test_the_ordinary_chords_are_unchanged() -> None:
    assert _keys("press enter") == ("return",)
    assert _keys("press cmd+c") == ("cmd", "c")
    assert _keys("press the escape key") == ("escape",)
    assert _keys("press cmd plus") == ("cmd", "+")
    assert _keys("press cmd+-") == ("cmd", "-")


def test_the_key_count_is_still_bounded() -> None:
    assert _keys("press a b c d e f") is None
    assert _keys("press cmd+shift+ctrl+alt+fn+a") is None
    assert _keys("press +") is None
    assert _keys("press nonsense") is None
