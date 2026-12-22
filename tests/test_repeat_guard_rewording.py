"""The repeated-step guard compares parsed actions, not the model's wording (#2306)."""

import asyncio

import pytest

from freefall.commands import action_key, parse_line
from test_brain import _clicks, _live

SPELLINGS = ["click 1 1", "click  1  1", "click 1, 1", "CLICK 1 1", "click 1 1 left", "click \u0661 \u0661"]


def test_every_spelling_parses_to_one_action() -> None:
    keys = {action_key(parse_line(s, width=1280, height=800)) for s in SPELLINGS}
    assert len(keys) == 1, keys


@pytest.mark.parametrize("other", SPELLINGS[1:])
def test_a_reworded_repeat_is_still_a_repeat(other) -> None:
    brain, _, backend, _ = _live([f"{SPELLINGS[0]}\n", f"{other}\n", f"{SPELLINGS[0]}\n"])
    result = asyncio.run(brain.run("select"))
    assert result.status == "stuck", f"{other!r} reset the repeat count"
    assert _clicks(backend) == 2, f"{other!r} let a third click through"


def test_identical_lines_still_stop() -> None:
    brain, _, backend, _ = _live(["click 1 1\n"] * 3)
    result = asyncio.run(brain.run("select"))
    assert result.status == "stuck" and _clicks(backend) == 2


def test_a_genuinely_different_action_still_resets() -> None:
    brain, _, backend, _ = _live(["click 1 1\n", "click 20 20\n", "click 1 1\n"], max_turns=3)
    result = asyncio.run(brain.run("select"))
    assert result.status != "stuck"
    assert _clicks(backend) == 3


def test_a_different_button_is_a_different_action() -> None:
    keys = {action_key(parse_line(s, width=1280, height=800)) for s in ("click 1 1", "click 1 1 right")}
    assert len(keys) == 2


def _table(title: str, table: str = "t1", value: str = ""):
    from freefall.elements import ElementTable

    return ElementTable(table, 1, 800, 600, {27: dict(role="field", title=title, value=value, x=10, y=10, w=300, h=40)})


def _el_key(table: str, title: str, value: str = "") -> str:
    return action_key(parse_line('type #27 "sample"', elements=_table(title, table=table, value=value)))


def test_a_refreshed_table_does_not_change_the_action() -> None:
    assert _el_key("t1", "Search") == _el_key("t2", "Search")


def test_the_field_filling_up_does_not_change_the_action() -> None:
    assert _el_key("t1", "Search", "") == _el_key("t2", "Search", "sample") == _el_key("t3", "Search", "samplesample")


def test_a_different_field_is_still_a_different_action() -> None:
    assert _el_key("t1", "Search") != _el_key("t2", "City")
    assert _el_key("t1", "Search") != action_key(parse_line('type #27 "other"', elements=_table("Search")))
