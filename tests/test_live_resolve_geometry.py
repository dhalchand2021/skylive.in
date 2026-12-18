"""An AX row with no geometry must not win the match.

resolve.py reads the same field with two opposite defaults, 141 lines apart:

  line 151  if c.get("w", 1) <= 0 or c.get("h", 1) <= 0:   -> missing counts as 1
  line 292  [c for c in cands if c.get("w", 0) > 0 and c.get("h", 0) > 0]

So the fuzzy tier gives a row with no frame full marks, while the choice tier
excludes exactly those rows. A geometry-less duplicate therefore beats the
laid-out copy, and _found then subscripts c["x"] with no default.
"""

from __future__ import annotations

import pytest

from freefall.live.resolve import match_ax, score_candidate, words

LAID_OUT = {"role": "AXButton", "title": "Save draft", "x": 100, "y": 200, "w": 80, "h": 24}
NO_GEOMETRY = {"role": "AXButton", "title": "Save draft"}
NO_SIZE = {"role": "AXButton", "title": "Save draft", "x": 100, "y": 200}
ZERO_SIZE = {"role": "AXButton", "title": "Save draft", "x": 100, "y": 200, "w": 0, "h": 0}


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
