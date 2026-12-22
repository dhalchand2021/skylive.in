"""Instant's press path routed every chord through a '+'->' ' replace and re-joined
with "+".join(words), which silently dropped a requested literal plus: the shared
parse_combo owns the trailing-"++" syntax, so "press cmd++" must yield cmd+"."""

import pytest

from freefall.commands import Command, parse_line
from freefall.instant import match, plan


def test_press_cmd_plus_plus_types_the_literal_plus():
    intent = match("press cmd++", app="Safari", platform="macos")
    assert intent is not None and intent.keys == ("cmd", "+")
    assert plan(intent, 640, 400) == ["press cmd++"]


def test_number_after_a_key_stays_separate():
    intent = match("press ctrl+f 4", app="Safari", platform="macos")
    assert intent is not None and intent.keys == ("control", "f", "4")
    assert plan(intent, 640, 400) == ["press control+f+4"]


def test_space_separated_chords_still_parse():
    intent = match("press cmd shift t", app="Safari", platform="macos")
    assert intent is not None and intent.keys == ("cmd", "shift", "t")


def test_plus_separated_chords_still_parse():
    intent = match("press cmd+t", app="Safari", platform="macos")
    assert intent is not None and intent.keys == ("cmd", "t")


@pytest.mark.parametrize(
    ("request_text", "keys"),
    [
        ("press cmd++", ("cmd", "+")),
        ("press plus", ("+",)),
        ("press ctrl+shift++", ("control", "shift", "+")),
        ("press ctrl shift++", ("control", "shift", "+")),
        ("press ctrl+f 4++", ("control", "f", "4", "+")),
    ],
)
def test_literal_plus_keeps_the_other_keys_separate(request_text, keys):
    intent = match(request_text, app="Safari", platform="macos")
    assert intent is not None and intent.keys == keys
    (line,) = plan(intent, 640, 400)
    parsed = parse_line(line)
    assert isinstance(parsed, Command)
    assert parsed.args["keys"] == list(keys)


@pytest.mark.parametrize("request_text", ["press cmd+++", "press +cmd++", "press cmd++shift++"])
def test_literal_plus_does_not_hide_an_empty_key(request_text):
    assert match(request_text, app="Safari", platform="macos") is None
