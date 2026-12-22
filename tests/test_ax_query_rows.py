"""An `ax.query` reply is JSON from the client, so a row is only scored when it
has the shape `AXElementInfo` promises: a role, a box of four ints, and string
name fields. A row that does not (a null width, no box, a list role) used to
raise inside the task that was resolving the target, so the task failed instead
of falling through to the choice and grounder tiers."""

import asyncio

from freefall.live.resolve import Resolver, ax_candidates

SEND = {"role": "AXButton", "title": "Send", "x": 100, "y": 50, "w": 80, "h": 30}
CANCEL = {"role": "AXButton", "title": "Cancel", "x": 300, "y": 50, "w": 80, "h": 30}


def test_a_row_without_a_box_is_dropped():
    assert ax_candidates([{"role": "AXButton", "title": "Send"}]) == []


def test_a_null_width_is_dropped():
    assert ax_candidates([{**CANCEL, "w": None}]) == []


def test_a_string_coordinate_is_dropped():
    assert ax_candidates([{**CANCEL, "x": "300"}]) == []


def test_a_role_that_is_not_a_string_is_dropped():
    assert ax_candidates([{**CANCEL, "role": ["AXButton"]}]) == []


def test_a_name_field_that_is_a_number_is_dropped():
    # `_choose` slices `value` for its question; a number there is a TypeError.
    assert ax_candidates([{**CANCEL, "value": 7}]) == []


def test_a_null_name_field_is_kept():
    assert ax_candidates([{**CANCEL, "title": None}]) == [{**CANCEL, "title": None}]


def test_well_formed_rows_keep_their_order():
    assert ax_candidates([SEND, CANCEL]) == [SEND, CANCEL]


def test_a_reply_that_is_not_a_list_is_no_candidates():
    assert ax_candidates({"role": "AXButton"}) == []
    assert ax_candidates(None) == []


def _find(rows, target="send"):
    async def go():
        async def ax_query():
            return rows

        resolver = Resolver(ax_query, None, lambda: None)
        return await resolver.find(target, wait_s=0.01)

    return asyncio.run(go())


def test_a_malformed_row_does_not_hide_the_row_the_user_meant():
    found = _find([{**CANCEL, "w": None}, SEND])
    assert found is not None
    assert found.label == "AXButton 'Send'"
    assert found.via == "ax"


def test_a_malformed_row_is_a_miss_not_a_failed_task():
    assert _find([{**CANCEL, "w": None}]) is None
