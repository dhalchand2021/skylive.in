"""The local planner and its dynamic command tool must teach the same shortcut."""

import re
from contextlib import closing

from test_brain import make
from test_chatgpt_provider import note, run_memory


def test_local_planner_and_chatgpt_tool_agree_on_the_new_tab_shortcut():
    async def finish(wire):
        call = note("item/tool/call", callId="c", tool="freefall_commands", arguments={"lines": ['done "ok"']})
        await wire.from_codex.put({"id": 7, **call})
        await wire.from_codex.put(note("turn/completed", turn={"id": "U", "status": "completed"}))

    async def plan(provider):
        brain, *_ = make("", max_turns=1)
        brain.provider = provider
        with closing(brain.tasks):
            return await brain.run("Describe the screen")

    result, wire = run_memory(finish, plan)
    assert result.status == "done"
    (start,) = [m["params"] for m in wire.sent if m.get("method") == "thread/start"]
    (tool,) = start["dynamicTools"]
    chord = re.compile(r"\b(?:cmd|ctrl)\+t\b")
    shortcuts = set(chord.findall(start["baseInstructions"]))
    assert len(shortcuts) == 1
    assert set(chord.findall(tool["description"])) == shortcuts
