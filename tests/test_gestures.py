"""Pointer lane: the move threshold must compare against the last sent point.

A step smaller than MOVE_MIN_PX is dropped on purpose, but the pointer only
moves when a `move` line is sent. Remembering a dropped step as the new
reference makes every later small step look small too, so slow motion never
reaches the target.
"""

from freefall.point.gestures import Gesture, Lane
from freefall.point.wire import Rect


def test_small_moves_accumulate_instead_of_being_lost():
    lane = Lane(Rect(0, 0, 300, 200))
    sent = []
    for i in range(11):  # eleven 2-px steps: 20 px of real motion
        sent += lane.lines(Gesture("move", i * 2 / 300, 0.5))
    assert sent == ["move 0 100", "move 4 100", "move 8 100", "move 12 100", "move 16 100", "move 20 100"]
    assert lane.cursor == (20, 100)


def test_jitter_around_the_last_sent_point_is_still_dropped():
    lane = Lane(Rect(0, 0, 300, 200))
    assert lane.lines(Gesture("move", 0.5, 0.5)) == ["move 150 100"]
    assert lane.lines(Gesture("move", 0.5033, 0.5)) == []  # 1 px
    assert lane.lines(Gesture("move", 0.5, 0.5)) == []  # back to the sent point
    assert lane.cursor == (150, 100)


def test_click_updates_the_last_sent_point():
    # A click commands the pointer to its target: a later move compares
    # against where the click sent the pointer, not the click's start.
    lane = Lane(Rect(0, 0, 100, 100), (10, 10))
    assert lane.lines(Gesture("click", 0.8, 0.8)) == ["click 80 80"]
    assert lane.lines(Gesture("move", 0.1, 0.1)) == ["move 10 10"]
    assert lane.cursor == (10, 10)


def test_right_click_and_double_click_also_update_the_last_sent_point():
    lane = Lane(Rect(0, 0, 100, 100), (10, 10))
    assert lane.lines(Gesture("right", 0.8, 0.8)) == ["click 80 80 right"]
    assert lane.lines(Gesture("move", 0.1, 0.1)) == ["move 10 10"]
    lane = Lane(Rect(0, 0, 100, 100), (10, 10))
    assert lane.lines(Gesture("double", 0.8, 0.8)) == ["double 80 80"]
    assert lane.lines(Gesture("move", 0.1, 0.1)) == ["move 10 10"]
