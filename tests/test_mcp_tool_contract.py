"""The parameter contract of the MCP tools a model has to call correctly.

`freefall_run_task` told the model to poll `freefall_task_status` "with task_id",
but that tool's parameter is `id`, so a model that followed the docstring was
refused. The status tool now takes either name (the record it answers with uses
`task_id`, so both readings are natural) and says which one is canonical.

A `choice` decision with no options and a `score` decision with no levels were
accepted too: the local decider reads `options or []` and answers an empty
choice, so the model got a confident-looking answer to a question it had not
asked. Both are refused now, where the model can still fix the call.

Offline: the real MCP server over an in-memory client session, with a bridge
that records the control calls. No model, no screen, no input, no network.
"""

import asyncio

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from freefall.mcp import build


class RecordingBridge:
    """Stands in for the brain: records the control call, answers like it."""

    def __init__(self):
        self.calls = []

    async def call(self, op, **args):
        self.calls.append((op, args))
        return {"task_id": 7, "state": "done"} if op == "task_status" else []

    async def close(self):
        pass


def tools(bridge):
    return create_connected_server_and_client_session(build(bridge))


def test_the_status_tool_takes_the_name_the_record_uses():
    async def run():
        bridge = RecordingBridge()
        async with tools(bridge) as c:
            result = await c.call_tool("freefall_task_status", {"task_id": 7})
            assert not result.isError
            assert bridge.calls == [("task_status", {"id": 7})]

    asyncio.run(run())


def test_the_canonical_name_still_works_and_wins():
    async def run():
        bridge = RecordingBridge()
        async with tools(bridge) as c:
            assert not (await c.call_tool("freefall_task_status", {"id": 7})).isError
            assert bridge.calls == [("task_status", {"id": 7})]
            # Both names, one number: the canonical one is used, no error.
            assert not (await c.call_tool("freefall_task_status", {"id": 7, "task_id": 7})).isError
            assert bridge.calls[-1] == ("task_status", {"id": 7})
            # Both names, two different numbers: `id` is the one that reaches the
            # session. Distinct values, so a reversed priority fails this test.
            assert not (await c.call_tool("freefall_task_status", {"id": 1, "task_id": 2})).isError
            assert bridge.calls[-1] == ("task_status", {"id": 1})
            # An explicit null on the canonical name falls back to the alias.
            assert not (await c.call_tool("freefall_task_status", {"id": None, "task_id": 2})).isError
            assert bridge.calls[-1] == ("task_status", {"id": 2})
            # Zero is a number, not a missing argument: it goes through as given.
            assert not (await c.call_tool("freefall_task_status", {"id": 0})).isError
            assert bridge.calls[-1] == ("task_status", {"id": 0})

    asyncio.run(run())


def test_a_status_call_with_no_number_is_refused():
    async def run():
        bridge = RecordingBridge()
        async with tools(bridge) as c:
            result = await c.call_tool("freefall_task_status", {})
            assert result.isError
            assert bridge.calls == []  # nothing reached the brain

    asyncio.run(run())


@pytest.mark.parametrize(
    "question, reason",
    [
        ({"name": "q", "kind": "choice", "instructions": "Which folder?"}, "two or more options"),
        ({"name": "q", "kind": "choice", "instructions": "Which folder?", "options": []}, "two or more options"),
        ({"name": "q", "kind": "choice", "instructions": "Which folder?", "options": ["Inbox"]}, "two or more options"),
        ({"name": "q", "kind": "score", "instructions": "How risky?"}, "needs levels"),
        ({"name": "q", "kind": "score", "instructions": "How risky?", "levels": 1}, "levels"),
    ],
)
def test_a_decision_missing_what_its_kind_needs_is_refused(question, reason):
    async def run():
        bridge = RecordingBridge()
        async with tools(bridge) as c:
            result = await c.call_tool("freefall_decide", {"questions": [question]})
            assert result.isError
            assert reason in result.content[0].text
            assert bridge.calls == []  # the decider was never asked

    asyncio.run(run())


def test_a_well_formed_decision_still_reaches_the_decider():
    async def run():
        bridge = RecordingBridge()
        async with tools(bridge) as c:
            for question in (
                {"name": "q", "kind": "predicate", "instructions": "Is a dialog open?"},
                {"name": "q", "kind": "choice", "instructions": "Which folder?", "options": ["Inbox", "Archive"]},
                {"name": "q", "kind": "score", "instructions": "How risky?", "levels": 5},
            ):
                assert not (await c.call_tool("freefall_decide", {"questions": [question]})).isError
            assert [op for op, _ in bridge.calls] == ["decide"] * 3

    asyncio.run(run())


def test_the_docs_name_the_parameter_the_tools_take():
    async def run():
        bridge = RecordingBridge()
        async with tools(bridge) as c:
            by_name = {tool.name: tool for tool in (await c.list_tools()).tools}
            status = by_name["freefall_task_status"]
            assert set(status.inputSchema["properties"]) == {"id", "task_id"}
            # The model reads the descriptions, so the name it is told to use
            # has to be one the tool takes.
            assert "task_id" in by_name["freefall_run_task"].description
            assert "`id`" in by_name["freefall_run_task"].description
            assert "canonical" in status.description

    asyncio.run(run())


def test_a_point_instruction_over_several_lines_stays_one_command_line():
    """A model writes instructions in prose, and prose wraps. The tool built the
    `point` line itself with its own escaping, which left a real line break in
    it, and the brain refuses any batch whose line holds one. The tool now uses
    the same quoter as the rest of the brain."""

    async def run():
        bridge = RecordingBridge()
        async with tools(bridge) as c:
            instruction = 'Click the "Apply"\nbutton\tbelow'
            assert not (await c.call_tool("freefall_point", {"instruction": instruction})).isError
            ((op, args),) = bridge.calls
            assert op == "act"
            (line,) = args["lines"]
            assert "\n" not in line and "\t" not in line
            assert line == 'point "Click the \\"Apply\\" button below"'
            # The brain's own parser reads it back as one printable instruction.
            from freefall.commands import parse_line

            parsed = parse_line(line, width=100, height=100)
            assert parsed.args["instruction"] == 'Click the "Apply" button below'


@pytest.mark.parametrize(
    "instruction, message",
    [
        # An empty line would otherwise reach the command parser and come back
        # as "invalid command batch", which names neither the tool nor the argument.
        ("", "point needs an instruction"),
        ("   ", "point needs an instruction"),
        ("\n\t", "point needs an instruction"),
        ("x" * 201, "1 to 200 printable characters"),
    ],
)
def test_a_point_instruction_the_lane_cannot_use_is_refused(instruction, message):
    async def run():
        bridge = RecordingBridge()
        async with tools(bridge) as c:
            result = await c.call_tool("freefall_point", {"instruction": instruction})
            assert result.isError
            assert message in result.content[0].text
            assert bridge.calls == []  # nothing reached the brain

    asyncio.run(run())
