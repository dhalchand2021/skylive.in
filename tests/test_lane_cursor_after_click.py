"""A click, a double, a right click and a scroll have to count as moves.

Those four are what this covers. Each positions the pointer before acting:
`act/windows.py` says so where it builds the inputs ("Mouse down/up and
scroll act at the cursor: position it first when the event carries
coordinates, matching QuartzBackend's placement"). `Lane.lines` recorded
only `move`, so after one of them the lane still believed the pointer was
wherever it last moved to, and the next step's small move was dropped by
MOVE_MIN_PX while the real pointer sat on whatever was clicked.

`hold` and `release` already recorded their point and are left as they are,
so `cursor` is not literally the last commanded point for those two: a
pending hold records with nothing sent, and a short release clicks at the
hold origin while recording the release. Both are pinned below as controls
rather than fixed, since each is a question of its own.
"""

from __future__ import annotations

import pytest

from freefall.point.gestures import DRAG_MIN_PX, MOVE_MIN_PX, Gesture, Lane
from freefall.point.wire import Rect

CAPTURE = Rect(0, 0, 1000, 1000)  # one frame pixel per 0.001


def _lane() -> Lane:
    return Lane(capture=CAPTURE)


@pytest.mark.parametrize(
    ("kind", "ticks", "line"),
    [
        ("click", 0, "click 500 400"),
        ("double", 0, "double 500 400"),
        ("right", 0, "click 500 400 right"),
        ("scroll", -3, "scroll 500 400 0 120"),
    ],
)
def test_a_positioned_gesture_records_where_it_put_the_pointer(kind, ticks, line) -> None:
    lane = _lane()
    assert lane.lines(Gesture("move", 0.100, 0.100)) == ["move 100 100"]
    assert lane.lines(Gesture(kind, 0.500, 0.400, ticks=ticks)) == [line]
    assert lane.cursor == (500, 400)


@pytest.mark.parametrize("kind", ["click", "double", "right", "scroll"])
def test_the_next_small_move_is_not_dropped_after_one(kind) -> None:
    # The pointer is at (500, 400) after the gesture, so a move to (101, 101)
    # is 698 px away and has to be sent, however close it is to (100, 100).
    lane = _lane()
    lane.lines(Gesture("move", 0.100, 0.100))
    lane.lines(Gesture(kind, 0.500, 0.400, ticks=-3))
    assert lane.lines(Gesture("move", 0.101, 0.101)) == ["move 101 101"]
    assert lane.cursor == (101, 101)


def test_a_small_move_after_a_move_is_still_dropped() -> None:
    # The control: MOVE_MIN_PX still does its job when nothing else moved the
    # pointer. This passes before the change too.
    lane = _lane()
    assert lane.lines(Gesture("move", 0.100, 0.100)) == ["move 100 100"]
    assert lane.lines(Gesture("move", 0.101, 0.101)) == []
    assert lane.cursor == (100, 100)
    assert MOVE_MIN_PX == 3


def test_a_drag_still_ends_at_the_release_point() -> None:
    # The control: hold and release already recorded their point, and must
    # keep recording the release rather than the hold.
    lane = _lane()
    lane.lines(Gesture("move", 0.100, 0.100))
    assert lane.lines(Gesture("hold", 0.100, 0.100)) == []
    assert lane.cursor == (100, 100)
    assert lane.lines(Gesture("release", 0.800, 0.600)) == ["drag 100 100 800 600"]
    assert lane.cursor == (800, 600)


def test_a_short_release_clicks_at_the_hold_and_records_the_release() -> None:
    # The control for the other gesture that reaches the same line. Under
    # DRAG_MIN_PX the release emits a click at the hold origin, and `cursor`
    # still takes the release point, so the two differ by up to 3 px. This is
    # what the file does before the change as well, and the boundary of what
    # the change claims: for `hold` and `release`, `cursor` is the gesture's
    # own point, not the point a line was sent to.
    lane = _lane()
    assert lane.lines(Gesture("hold", 0.100, 0.100)) == []
    assert lane.cursor == (100, 100)
    assert lane.lines(Gesture("release", 0.102, 0.100)) == ["click 100 100"]
    assert lane.cursor == (102, 100)
    assert DRAG_MIN_PX == 4


def test_a_first_move_is_always_sent() -> None:
    # The control: no cursor yet means nothing to measure against.
    lane = _lane()
    assert lane.lines(Gesture("move", 0.101, 0.101)) == ["move 101 101"]
