"""An AX row `_found` cannot place must not reach `_found`.

`_found` reads c["x"], c["y"], c["w"] and c["h"] with no default and does
arithmetic on all four. Two tiers feed it, and neither asked for all four:

  line 151  if c.get("w", 1) <= 0 or c.get("h", 1) <= 0:   -> missing counts as 1
  line 292  [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0]

The fuzzy tier gave a row with no frame full marks, so a geometry-less
duplicate beat the laid-out copy and `_found` raised KeyError on c["x"]. The
choice tier dropped a missing width, but a row with a width and a height and
no x passed it, could be the option the chooser picked, and raised the same
KeyError one tier later. Both now ask the one question `_found` needs
answered, through `placed`.
"""

from __future__ import annotations

import asyncio

import pytest

from freefall.decide.base import Answer
from freefall.live.resolve import Resolver, match_ax, score_candidate, words

LAID_OUT = {"role": "AXButton", "title": "Save draft", "x": 100, "y": 200, "w": 80, "h": 24}
NO_GEOMETRY = {"role": "AXButton", "title": "Save draft"}
NO_SIZE = {"role": "AXButton", "title": "Save draft", "x": 100, "y": 200}
ZERO_SIZE = {"role": "AXButton", "title": "Save draft", "x": 100, "y": 200, "w": 0, "h": 0}
NO_X = {"role": "AXButton", "title": "Save draft", "y": 200, "w": 80, "h": 24}
NO_Y = {"role": "AXButton", "title": "Save draft", "x": 100, "w": 80, "h": 24}
TEXT_X = {"role": "AXButton", "title": "Save draft", "x": "100", "y": 200, "w": 80, "h": 24}
BOOL_X = {"role": "AXButton", "title": "Save draft", "x": True, "y": 200, "w": 80, "h": 24}

SIZED_BUT_UNPLACED = [NO_X, NO_Y, TEXT_X, BOOL_X]
SIZED_IDS = ["no x", "no y", "x is a string", "x is a bool"]


class _Chooser:
    """A Decider that always takes the first option, and records what it saw."""

    def __init__(self) -> None:
        self.options: list[str] | None = None

    async def decide(self, questions):
        self.options = list(questions[0].options)
        return [Answer(name="target", kind="choice", choice=questions[0].options[0], confidence=1.0)]


def _find(target: str, rows: list[dict], chooser) -> tuple:
    """`Resolver.find` over one AX answer, with no grounder and no frame."""

    async def ax_query():
        return [dict(r) for r in rows]

    resolver = Resolver(ax_query, None, lambda: None, chooser=chooser)
    return asyncio.run(resolver.find(target, wait_s=0.0)), resolver.stats


@pytest.mark.parametrize("unusable", [NO_GEOMETRY, NO_SIZE, ZERO_SIZE], ids=["no geometry", "no size", "zero size"])
def test_a_row_without_usable_geometry_scores_zero(unusable):
    """A zero-sized row already scores 0; a row with the field missing must
    read the same way, not as a positive size."""
    assert score_candidate(words("Save draft"), None, unusable) == 0.0


@pytest.mark.parametrize("unusable", [NO_GEOMETRY, NO_SIZE, ZERO_SIZE], ids=["no geometry", "no size", "zero size"])
def test_the_laid_out_copy_wins(unusable):
    """An app can expose the same control twice, once laid out and once as a
    node with no frame. The one that can actually be clicked must win."""
    picked, _ = match_ax("Save draft", [unusable, LAID_OUT])
    assert picked is LAID_OUT, "the unusable duplicate won the match"
    picked, _ = match_ax("Save draft", [LAID_OUT, unusable])
    assert picked is LAID_OUT, "order changed the answer"


def test_a_usable_row_is_untouched():
    """The control: nothing about an ordinary row changes."""
    picked, score = match_ax("Save draft", [LAID_OUT])
    assert picked is LAID_OUT and score > 0.5


@pytest.mark.parametrize("row", SIZED_BUT_UNPLACED, ids=SIZED_IDS)
def test_the_choice_tier_drops_a_row_it_cannot_place(row):
    """A width and a height were the whole test, so a row with both and no
    usable x or y was offered as an option, chosen, and sent to `_found`,
    which raised KeyError out of `find` with the question already paid for."""
    chooser = _Chooser()
    found, stats = _find("Save draft", [row], chooser)
    assert found is None
    assert chooser.options is None, "the row was still offered as an option"
    assert stats["miss"] == 1 and stats["ax_choice"] == 0


@pytest.mark.parametrize("row", SIZED_BUT_UNPLACED, ids=SIZED_IDS)
def test_the_question_numbers_only_the_rows_it_can_place(row):
    """Mixed table: the unplaceable row must not take a number, or `second`
    in the answer means a different row than the one the question showed."""
    other = {"role": "AXButton", "title": "Discard", "x": 300, "y": 400, "w": 70, "h": 24}
    chooser = _Chooser()
    found, stats = _find("the one I meant", [row, other], chooser)
    assert chooser.options == ["1. AXButton 'Discard'", "none of these"]
    assert found is not None and (found.x, found.y) == (335, 412)
    assert stats["ax_choice"] == 1


def test_the_choice_tier_still_answers_for_a_laid_out_row():
    """The control for the tier: a row with all four fields is offered and
    returned as before. `Save draft` would match in the AX tier, so the
    target here is one no row scores on."""
    chooser = _Chooser()
    found, stats = _find("the one I meant", [LAID_OUT], chooser)
    assert chooser.options == ["1. AXButton 'Save draft'", "none of these"]
    assert found is not None and found.via == "ax+choice"
    assert (found.x, found.y) == (140, 212)
    assert stats["ax_choice"] == 1


@pytest.mark.parametrize(
    "row",
    [LAID_OUT, {**LAID_OUT, "x": 0, "y": 0}, {**LAID_OUT, "x": -5.5, "y": 200.5}],
    ids=["ordinary", "at the origin", "negative and fractional"],
)
def test_a_row_with_all_four_is_still_scored(row):
    """The control for the rule itself: a zero or negative coordinate is a
    real place on a multi-display desktop, and AX reports floats. None of
    those may read as absent."""
    assert score_candidate(words("Save draft"), None, row) > 0.5
