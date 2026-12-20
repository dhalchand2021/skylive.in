"""The privacy guard's inputs come from a client's AX answer and from callers,
and three of them were compared or unpacked before they were checked: a window
rect with a string or a null size was a TypeError, a rect of three values was an
unpack ValueError, an empty element list was "min() iterable argument is empty",
and an inverted box was Pillow's "x1 must be greater than or equal to x0".
None of those names the input, and each turns a malformed mask into a crash
instead of a frame the guard can refuse."""

import io

import pytest
from PIL import Image

from freefall.privacy import FrameGuard, box_around, check, lit_outside, lit_outside_rects


def jpeg(size=(40, 30), lit=(0, 0, 40, 30)) -> bytes:
    im = Image.new("L", size, 0)
    for x in range(lit[0], min(lit[2], size[0])):
        for y in range(lit[1], min(lit[3], size[1])):
            im.putpixel((x, y), 255)
    b = io.BytesIO()
    im.save(b, "JPEG")
    return b.getvalue()


# ----------------------------------------------------------------- rects
def test_a_rect_with_a_string_size_is_dropped_not_a_type_error():
    guard = FrameGuard([["0", "0", "10", "10"], [0, 0, 10, 10]])
    assert guard.by_size == {}
    assert guard.any_size == [[0, 0, 10, 10]]


def test_a_rect_with_a_null_size_is_dropped():
    guard = FrameGuard([[0, 0, None, 10]])
    assert guard.any_size == []


def test_a_rect_of_three_values_is_dropped_by_the_frame_check():
    assert lit_outside_rects(jpeg(), [[0, 0, 10]]) == 1.0


def test_a_bool_size_is_dropped():
    assert FrameGuard([[0, 0, True, 10]]).any_size == []


def test_a_good_rect_is_still_learned():
    guard = FrameGuard([[10, 10, 20, 20]])
    assert guard.any_size == [[10, 10, 20, 20]]


def test_a_learned_rect_still_passes_a_frame_inside_it():
    frame = jpeg((40, 30), (10, 10, 30, 30))
    guard = FrameGuard([[10, 10, 20, 20]], size=(40, 30))
    assert guard(frame)


# ------------------------------------------------------------------ boxes
def test_an_empty_element_list_is_refused_by_name():
    with pytest.raises(ValueError, match="at least one rect"):
        box_around([])


def test_an_inverted_box_is_refused_by_name():
    with pytest.raises(ValueError, match="x0 <= x1"):
        lit_outside(jpeg(), (30, 10, 10, 20))


def test_a_box_that_is_not_four_numbers_is_refused_by_name():
    with pytest.raises(ValueError, match="four numbers"):
        lit_outside(jpeg(), (0, 0, "10", 10))
    with pytest.raises(ValueError, match="four numbers"):
        lit_outside(jpeg(), (0, 0, 10))


def test_a_box_past_the_frame_edge_is_still_measured():
    # Clipping is unchanged: only an inverted or non-numeric box is refused.
    assert lit_outside(jpeg((40, 30), (0, 0, 0, 0)), (0, 0, 400, 300)) == 0.0


def test_check_refuses_an_inverted_box_by_name():
    with pytest.raises(ValueError, match="x0 <= x1"):
        check(jpeg(), (30, 10, 10, 20))


# ---------------------------------------- the type boundary, both paths
# The two conversion paths take geometry of different shapes: a rect is a list
# of four numbers as the client's JSON gives it, a box is a tuple or a list of
# four corner numbers. Each test below runs the same frame through the valid
# control and the invalid geometry, so the result of each path is written down
# next to the other.
def test_a_rect_at_the_smallest_positive_size_is_kept_and_a_zero_size_is_dropped():
    assert FrameGuard([[10, 10, 1, 1]]).any_size == [[10, 10, 1, 1]]
    assert FrameGuard([[10, 10, 0, 1]]).any_size == []
    assert FrameGuard([[10, 10, 1, 0]]).any_size == []


def test_a_float_rect_truncates_and_a_tuple_rect_is_not_a_rect():
    assert FrameGuard([[10.7, 10.7, 20.2, 20.2]]).any_size == [[10, 10, 20, 20]]
    # The AX answer is JSON, so a rect arrives as a list; a tuple is not one.
    assert FrameGuard([(10, 10, 20, 20)]).any_size == []


def test_an_invalid_rect_holds_the_frame_the_valid_control_passes():
    frame = jpeg((40, 30), (10, 10, 30, 30))
    control = FrameGuard([[10, 10, 20, 20]], size=(40, 30))
    assert control(frame)
    assert (control.passed, control.held, control.blocked, control.tripped) == (1, 0, 0, None)
    # The same frame with a rect the AX answer mangled into strings: HEAD raised
    # TypeError out of `r[2] > 0`. The rect is dropped now, so no rects means
    # nothing passes, and that is a held frame, not a blocked one.
    broken = FrameGuard([["10", "10", "0", "20"]], size=(40, 30))
    assert not broken(frame)
    assert (broken.passed, broken.held, broken.blocked, broken.tripped) == (0, 1, 0, None)


def test_a_box_of_zero_width_is_measured_where_an_inverted_one_is_refused():
    frame = jpeg((40, 30), (10, 10, 30, 30))
    assert lit_outside(frame, (10, 10, 10, 30)) >= 0.0  # x0 == x1 is a box
    with pytest.raises(ValueError, match="x0 <= x1"):
        lit_outside(frame, (10, 30, 10, 10))


def test_a_box_may_be_a_list_and_a_float_box_truncates():
    frame = jpeg((40, 30), (10, 10, 30, 30))
    assert lit_outside(frame, [10, 10, 30, 30]) == lit_outside(frame, (10, 10, 30, 30))
    assert lit_outside(frame, (10.9, 10.9, 30.9, 30.9)) == lit_outside(frame, (10, 10, 30, 30))
