"""A malformed `changed_rect` must not raise out of `_small_change`.

media.frame.meta carries `changed_rect` straight into Frame.meta: session.py
validates `seq` and `display` and nothing else, and jsonschema appears nowhere
in src/, so the protocol's "array of integers, maxItems 4" is not enforced at
run time. `_already_changing` checks every element's type before using it;
`_small_change`, five lines below it, checked only the list and its length and
then multiplied rect[2] by rect[3].
"""

from __future__ import annotations

import asyncio

import pytest
from test_server import client, send

BAD = [
    ["0", "0", "10", "10"],  # a client that formatted its numbers
    [0, 0, "10", 10],
    [0, 0, None, 10],
    [0, 0, [1], 10],
    [0, 0, {}, 10],
]


async def meta(ws, s, rect):
    await send(ws, "media.frame.meta", seq=17, display=7, changed_rect=rect)
    await asyncio.sleep(0.05)
    f = s.ring.newest()
    assert f.meta.get("changed_rect") == rect  # it really reaches the brain
    return f


@pytest.mark.parametrize("rect", BAD)
def test_a_malformed_rect_reads_as_no_small_change(rect) -> None:
    async def run():
        async with client() as (ws, s):
            f = await meta(ws, s, rect)
            b = s.brain(planning=True)
            # `_already_changing` has always answered False here. `_small_change`
            # raised TypeError, and its only caller is the _replan_watch task,
            # whose exception nobody retrieves: the turn then runs with
            # mid-stream stale-plan detection switched off.
            assert b._already_changing(f) is False
            assert b._small_change(f) is False

    asyncio.run(run())



@pytest.mark.parametrize(
    "rect,small",
    [([], True), ([0, 0, 1, 1], True), ([0, 0, 10_000, 10_000], False), ([0, 0, 1, 1, 1], False)],
)
def test_a_well_formed_rect_is_unchanged(rect, small) -> None:
    async def run():
        async with client() as (ws, s):
            f = await meta(ws, s, rect)
            assert s.brain(planning=True)._small_change(f) is small

    asyncio.run(run())
