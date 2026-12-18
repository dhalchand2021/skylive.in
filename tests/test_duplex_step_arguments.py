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
