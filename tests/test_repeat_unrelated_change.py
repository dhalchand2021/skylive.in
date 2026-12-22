"""The same click again on a button that did not change is a repeat, even
when something unrelated on the screen moved: a clock, a spinner, or an
animated badge (#2607 / #95).
"""

import asyncio
from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from freefall.types import Frame
from test_brain import DISPLAY, _clicks, _live

W, H = 1280, 831
BUTTON = (620, 450, 720, 500)  # the click lands at 670 475
WARNING = "exactly the same actions as last turn"


def screen(tick=0, corner=False, page=False, button=False, counter=None):
    img = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(img)
    draw.rectangle(BUTTON, fill="navy")
    if corner:
        draw.rectangle((1230, 8, 1267, 45), fill=(30 + tick * 23 % 200, 90, 40))
    if page is not False:
        step = tick if page is True else page
        draw.rectangle((100, 100, 1180, 400), fill=(40, 40 + (30 + step * 37) % 200, 200))
    if button:
        draw.rectangle((640, 465, 640 + 10 * (tick % 6 + 1), 485), fill="yellow")
    if counter is not None:
        draw.text((1120, 20), f"Step {counter + 1} of 9", fill="black")
    out = BytesIO()
    img.save(out, format="JPEG")
    return out.getvalue()


def frame_at(brain, jpeg, display=DISPLAY, **meta):
    newest = brain.ring.newest()
    brain.ring.push(Frame(jpeg, W, H, newest.t if newest else brain.clock.now(), display=display, meta=meta))


def run_pushing(push, task, script="click 670 475\n", planning=None, max_turns=6):
    brain, planner, backend, _ = _live(script, max_turns=max_turns, early_done_threshold=None)
    push(brain, 0)
    dispatch = brain.executor.execute
    ticks = iter(range(1, 100))
    turns = iter(range(1, 100))

    async def execute(cmd, frame):
        result = await dispatch(cmd, frame)
        push(brain, next(ticks))
        return result

    brain.executor.execute = execute
    if planning is not None:
        stream = planner.stream

        def planned(*args, **kwargs):
            planning(brain, next(turns))
            return stream(*args, **kwargs)

        planner.stream = planned
    try:
        result = asyncio.run(brain.run(task))
        warned = any(WARNING in str(m.content) for call in planner.calls for m in call["messages"])
        positions = [e.x for e in backend.posted if e.kind == "mouse_down"]
        return (result.status, result.turns, _clicks(backend), warned), positions
    finally:
        brain.tasks.close()


def clock_ticks(brain, n):
    frame_at(brain, screen(100 + n, corner=True))


def run_repeating(script, task, changes=None, max_turns=6, planning=clock_ticks):
    def push(brain, tick):
        if changes is not None or not tick:
            frame_at(brain, changes(tick) if changes else screen())

    return run_pushing(push, task, script, planning if changes else None, max_turns)[0]


@pytest.mark.parametrize("corner", [False, True], ids=["still-page", "animated-corner"])
def test_a_repeated_click_stops_by_turn_3_even_with_unrelated_animation(corner):
    changes = (lambda tick: screen(tick, corner=True)) if corner else None
    assert run_repeating("click 670 475\n", "open the video player", changes) == ("stuck", 3, 2, True)


def test_a_corner_that_animates_in_several_frames_a_turn_still_repeats():
    def push(brain, tick):
        for step in range(3 if tick else 1):
            frame_at(brain, screen(tick * 3 + step, corner=True))

    outcome, _ = run_pushing(push, "open the video player", planning=clock_ticks)
    assert outcome == ("stuck", 3, 2, True)


def test_control_next_that_changes_the_page_is_progress():
    status, turns, clicks, warned = run_repeating(
        "click 670 475\n", "finish the setup wizard", lambda tick: screen(tick, corner=True, page=True)
    )
    assert (status, turns, clicks, warned) == ("max_turns", 6, 6, False)


@pytest.mark.parametrize("clock", [False, True], ids=["quiet-page", "clock-ticking"])
def test_control_next_that_changes_only_a_small_step_counter_is_progress(clock):
    def planning(brain, n):
        frame_at(brain, screen(100 + n, corner=True, counter=n - 1))

    status, turns, clicks, warned = run_repeating(
        "click 670 475\n",
        "go to the last step of the setup wizard",
        lambda tick: screen(tick, corner=clock, counter=tick),
        planning=planning if clock else (lambda brain, n: None),
    )
    assert (status, turns, clicks, warned) == ("max_turns", 6, 6, False)


def test_control_a_corner_never_seen_changing_on_its_own_keeps_the_old_rule():
    status, turns, clicks, warned = run_repeating(
        "click 670 475\n",
        "open the video player",
        lambda tick: screen(tick, corner=True),
        planning=lambda brain, n: None,
    )
    assert (status, turns, clicks, warned) == ("max_turns", 6, 6, False)


def test_control_a_click_that_changes_its_own_button_is_progress():
    status, turns, clicks, warned = run_repeating(
        "click 670 475\n", "add one more item", lambda tick: screen(tick, corner=True, button=True)
    )
    assert (status, turns, clicks, warned) == ("max_turns", 6, 6, False)


def test_control_a_scroll_keeps_the_old_rule():
    status, turns, _, warned = run_repeating(
        "scroll 640 400 0 500\n", "find the pricing table", lambda tick: screen(tick, corner=True)
    )
    assert (status, turns, warned) == ("max_turns", 6, False)


def test_control_a_turn_with_a_click_and_a_key_keeps_the_old_rule():
    status, turns, _, warned = run_repeating(
        "click 670 475\npress tab\n", "move to the next field", lambda tick: screen(tick, corner=True)
    )
    assert (status, turns, warned) == ("max_turns", 6, False)


def test_control_frames_that_do_not_decode_keep_the_old_rule():
    def push(brain, tick):
        frame_at(brain, b"\xff\xd8page" + bytes([brain.ring.seq % 256]))

    outcome, _ = run_pushing(push, "finish the setup wizard", planning=clock_ticks, max_turns=5)
    assert outcome[:3] == ("max_turns", 5, 5)


def test_control_a_button_that_acknowledges_for_a_moment_is_progress():
    def push(brain, tick):
        if tick:
            frame_at(brain, screen(tick, corner=True, button=True))
        frame_at(brain, screen(tick, corner=True))

    outcome, _ = run_pushing(push, "acknowledge each item as it becomes ready", planning=clock_ticks)
    assert outcome == ("max_turns", 6, 6, False)


def test_control_a_capture_that_moves_to_another_display_is_progress():
    right = replace(DISPLAY, display_id=DISPLAY.display_id + 1, x=DISPLAY.x + DISPLAY.width_pt)

    def push(brain, tick):
        frame_at(brain, screen(tick, corner=True), display=right if tick % 2 else DISPLAY)

    def planning(brain, n):
        frame_at(brain, screen(100 + n, corner=True), display=brain.ring.newest().display)

    outcome, positions = run_pushing(push, "acknowledge each item as it becomes ready", planning=planning)
    assert len(set(positions)) == 2
    assert outcome == ("max_turns", 6, 6, False)


@pytest.mark.parametrize("key,values", [("scale", (2, 1)), ("region", ([0, 0, 1512, 982], [0, 0, 756, 491]))])
def test_control_a_capture_mapping_change_in_meta_is_progress(key, values):
    def push(brain, tick):
        frame_at(brain, screen(tick, corner=True), **{key: values[tick % 2]})

    def planning(brain, n):
        frame_at(brain, screen(100 + n, corner=True), **{key: brain.ring.newest().meta.get(key)})

    outcome, _ = run_pushing(push, "acknowledge each item as it becomes ready", planning=planning)
    assert outcome == ("max_turns", 6, 6, False)


def test_control_frames_that_left_the_ring_unseen_keep_the_old_rule():
    def push(brain, tick):
        for step in range(10 if tick else 1):
            frame_at(brain, screen(tick * 10 + step, corner=True))

    outcome, _ = run_pushing(push, "acknowledge each item as it becomes ready", planning=clock_ticks)
    assert outcome == ("max_turns", 6, 6, False)


def test_control_a_large_area_changing_on_its_own_is_not_taken_as_unrelated():
    def planning(brain, n):
        frame_at(brain, screen(100 + n, page=True))

    status, turns, clicks, warned = run_repeating(
        "click 670 475\n",
        "go to the last step of the setup wizard",
        lambda tick: screen(tick, counter=tick),
        planning=planning,
    )
    assert (status, turns, clicks, warned) == ("max_turns", 6, 6, False)


@pytest.mark.parametrize("after_click", ["back-to-ready", "stays-changed"])
@pytest.mark.parametrize("clock", [False, True], ids=["quiet", "clock-ticking"])
def test_control_a_target_that_changes_before_the_click_is_progress(after_click, clock):
    def planning(brain, n):
        frame_at(brain, screen(100 + n, corner=clock, button=True))

    def changes(tick):
        return screen(100 + tick + 1, corner=clock, button=after_click == "stays-changed")

    status, turns, clicks, warned = run_repeating(
        "click 670 475\n", "acknowledge each notification", changes, planning=planning
    )
    assert (status, turns, clicks, warned) == ("max_turns", 6, 6, False)


def test_control_a_page_that_loads_late_while_the_planner_thinks_is_progress():
    def planning(brain, n):
        frame_at(brain, screen(100 + 2 * n, corner=True, page=n - 1))

    def changes(tick):
        return screen(101 + 2 * tick, corner=True, page=max(tick - 1, 0))

    status, turns, clicks, warned = run_repeating(
        "click 670 475\n", "go to the last step of the setup wizard", changes, planning=planning
    )
    assert (status, turns, clicks, warned) == ("max_turns", 6, 6, False)
