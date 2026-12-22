"""step.start carries `arguments` the same way function_call does.

The function_call branch parses a JSON string and has a test saying so
(test_live_duplex.py:255, "string arguments are parsed"). The step.start
branch ten lines below passes the value straight through, so a tool call that
arrives as a step hands agent.py a str where it expects a mapping.
"""

from __future__ import annotations

import pytest

from freefall.live import interactions as ia


def mapped(ev: dict) -> list:
    backend = object.__new__(ia.GeminiInteractionsBackend)
    return backend._map(ev, {})


def step(arguments) -> dict:
    return {
        "event_type": "step.start",
        "step": {"type": "function_call", "id": "s1", "name": "find", "arguments": arguments},
    }


def call(arguments) -> dict:
    """The sibling event, so every case below can be asked of both forms.
    They read the same field and must give the same answer, which is the
    whole point of the shared function."""
    return {"event_type": "function_call", "call_id": "c1", "name": "find", "arguments": arguments}


BOTH = [step, call]
BOTH_IDS = ["step.start", "function_call"]


def test_a_json_string_is_parsed() -> None:
    (out,) = mapped(step('{"target": "field"}'))
    assert out.args == {"target": "field"}


def test_a_mapping_is_passed_through() -> None:
    (out,) = mapped(step({"target": "field"}))
    assert out.args == {"target": "field"}


def test_unparsable_text_is_kept_as_raw() -> None:
    (out,) = mapped(step("not json"))
    assert out.args == {"_raw": "not json"}


def test_nothing_becomes_an_empty_mapping() -> None:
    for empty in (None, {}):
        (out,) = mapped(step(empty))
        assert out.args == {}


def test_an_empty_string_is_kept_as_raw() -> None:
    # Matches the function_call branch exactly: it has always answered
    # {"_raw": ""} here, and this change does not alter that.
    (out,) = mapped(step(""))
    assert out.args == {"_raw": ""}


@pytest.mark.parametrize("arguments", ['{"target": "field"}', {"target": "field"}, "not json", None, ""])
def test_the_args_can_always_be_splatted(arguments) -> None:
    # agent.py:572 does `handler(**ev.args)` and :482 does `ev.args.get(...)`.
    (out,) = mapped(step(arguments))
    assert isinstance(out.args, dict), f"{out.args!r} is not a mapping"
    dict(**out.args)


def test_the_sibling_branch_still_agrees() -> None:
    # The control: function_call was always right, and must stay right.
    (out,) = mapped({"event_type": "function_call", "call_id": "c1", "name": "find", "arguments": '{"target": "f"}'})
    assert out.args == {"target": "f"}


# Raised on review: every shape, asked of both event forms rather than one,
# since a shared reader that is only exercised through one branch is a shared
# reader in name.
SHAPES = [
    ('{"target": "field"}', {"target": "field"}, "a json object"),
    ({"target": "field"}, {"target": "field"}, "a mapping"),
    ("not json", {"_raw": "not json"}, "unparsable text"),
    ("", {"_raw": ""}, "an empty string"),
    (None, {}, "nothing"),
    ({}, {}, "an empty mapping"),
    ("[1, 2]", {"_raw": [1, 2]}, "a json list"),
    ([1, 2], {"_raw": [1, 2]}, "a list"),
    ("5", {"_raw": 5}, "a json number"),
    (5, {"_raw": 5}, "a number"),
    ("null", {"_raw": None}, "json null"),
    (True, {"_raw": True}, "a bool"),
]
SHAPE_IDS = [s[2] for s in SHAPES]


@pytest.mark.parametrize("make", BOTH, ids=BOTH_IDS)
@pytest.mark.parametrize("arguments,expected,label", SHAPES, ids=SHAPE_IDS)
def test_both_event_forms_read_arguments_the_same_way(make, arguments, expected, label) -> None:
    (out,) = mapped(make(arguments))
    assert out.args == expected, f"{label} on {make.__name__}: {out.args!r}"
    dict(**out.args)  # agent.py:572 splats it


def test_a_list_or_a_number_is_kept_rather_than_dropped() -> None:
    """Named on its own because it is a change of answer, not only a test. An
    earlier form of this branch returned {} for anything that was not a
    mapping after parsing, so a model that sent a list got silence; the
    docstring already claimed otherwise. Keeping it under `_raw` is what
    #1880 does and it agrees with the text-that-is-not-JSON case next to it:
    there is a difference between "sent nothing" and "sent something I cannot
    use", and only the first should read as {}."""
    assert ia._tool_args([1, 2]) == {"_raw": [1, 2]}
    assert ia._tool_args(5) == {"_raw": 5}
    assert ia._tool_args(None) == {}


def test_a_step_carrying_only_a_call_id_names_no_call_yet() -> None:
    """Asked for on review, and it belongs to #1800 rather than to this
    branch. `function_call` reads `call_id or id`; `step.start` reads `id`
    alone, so a step that names its call with `call_id` yields an event whose
    call_id is empty, and the reply cannot be matched to the request. The
    arguments are read correctly either way, which is this branch's half.
    Pinned as it stands so #1800's change to it is visible as a change."""
    ev = {
        "event_type": "step.start",
        "step": {"type": "function_call", "call_id": "c9", "arguments": '{"target": "field"}'},
    }
    (out,) = mapped(ev)
    assert out.args == {"target": "field"}
    assert out.call_id == "", "this now reads call_id; see #1800"
    assert out.name == ""

    # The sibling, for contrast: the same field, read.
    (out,) = mapped({"event_type": "function_call", "call_id": "c9", "arguments": '{"target": "field"}'})
    assert out.call_id == "c9"


def test_a_step_that_is_not_a_function_call_yields_nothing() -> None:
    """The control for the branch around the shared reader: only a
    function_call step becomes a tool call, so none of the above can be
    reached by a step of another type."""
    assert mapped({"event_type": "step.start", "step": {"type": "thinking", "id": "s1"}}) == []
    assert mapped({"event_type": "step.start", "step": {}}) == []
