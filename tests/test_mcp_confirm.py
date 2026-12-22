"""freefall_confirm: an MCP client relays the user's answer to a pending
confirmation, for example from their phone while they are away from the Mac.

The pill on the Mac stays the default and only answer: the tool is off unless
the user sets `mcp_confirm`. When on, it answers the one step the gate is
waiting on, by the id MCP shows, and nothing else. It cannot turn
confirmations off, answer a step that already ended, or guess an id.

Offline: the test brain, a fake planner and decider, the in-memory MCP client.
"""

import asyncio
import json

from mcp.shared.memory import create_connected_server_and_client_session

from freefall.config import CWD_CONFIG_UNTRUSTED, Config, load_config
from freefall.mcp import build
from freefall.safety.gate import SafetyGate, Verdict
from test_server import client, send, until


def ask_every_time(monkeypatch):
    async def risky(self, cmd, frame=None, context="", under="", targets=(), held=(), app=None):
        return Verdict("confirm", "risk 0.90 >= 0.6", 0.9)

    monkeypatch.setattr(SafetyGate, "assess", risky)


async def until_commands(ws):
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            if event["type"] == "computer.commands":
                return event["data"]


def text(result) -> str:
    return " ".join(part.text for part in result.content if getattr(part, "text", None))


async def pending(ws, c):
    """Start a step that asks, and return the confirmation MCP shows for it."""
    await send(ws, "answer.insert", text="Pay the invoice now")
    q = await until(ws, "confirm.request")
    shown = json.loads((await c.call_tool("freefall_observe", {})).content[0].text)["confirmation"]
    assert shown["id"] == q["confirm_id"] and shown["summary"] == q["summary"]
    assert 0 < shown["expires_in_s"] <= 60
    return shown


def test_off_by_default_and_the_pill_still_answers(monkeypatch):
    ask_every_time(monkeypatch)

    async def run():
        async with client("background") as (ws, s), create_connected_server_and_client_session(build(s)) as c:
            assert s.cfg.mcp_confirm is False
            shown = await pending(ws, c)
            result = await c.call_tool("freefall_confirm", {"id": shown["id"], "approve": True})
            assert result.isError and "mcp_confirm" in text(result)
            assert not s.acted
            # The app's answer still works, and the pending step is gone afterwards.
            await send(ws, "confirm.reply", confirm_id=shown["id"], approved=False)
            assert "denied" in (await asyncio.wait_for(s.job, 3))[-1]
            assert s.waiting_confirm is None
            assert json.loads((await c.call_tool("freefall_observe", {})).content[0].text)["confirmation"] is None

    asyncio.run(run())


def test_an_approval_over_mcp_runs_the_step(monkeypatch):
    ask_every_time(monkeypatch)

    async def run():
        async with client("background") as (ws, s), create_connected_server_and_client_session(build(s)) as c:
            s.cfg.mcp_confirm = True
            shown = await pending(ws, c)
            result = await c.call_tool("freefall_confirm", {"id": shown["id"], "approve": True})
            assert not result.isError and json.loads(text(result)) == {"id": shown["id"], "approved": True}
            # The label leaves "Waiting for you", which closes the pill on the Mac.
            await until(ws, "computer.label.updated", label="Working")
            cmd = (await until_commands(ws))["cmds"][0]
            assert cmd["line"] == 'type "Pay the invoice now"'
            # The id answered once: a second answer is refused.
            again = await c.call_tool("freefall_confirm", {"id": shown["id"], "approve": False})
            assert again.isError and "no pending confirmation" in text(again)
            # Confirmations stay on: an MCP approval never turns them off.
            assert s.confirmations is True and s.cfg.confirmations is True

    asyncio.run(run())


def test_a_decline_over_mcp_stops_the_step(monkeypatch):
    ask_every_time(monkeypatch)

    async def run():
        async with client("background") as (ws, s), create_connected_server_and_client_session(build(s)) as c:
            s.cfg.mcp_confirm = True
            shown = await pending(ws, c)
            result = await c.call_tool("freefall_confirm", {"id": shown["id"], "approve": False})
            assert json.loads(text(result)) == {"id": shown["id"], "approved": False}
            assert "denied" in (await asyncio.wait_for(s.job, 3))[-1]
            assert not s.acted and s.waiting_confirm is None

    asyncio.run(run())


def test_a_wrong_id_answers_nothing(monkeypatch):
    ask_every_time(monkeypatch)

    async def run():
        async with client("background") as (ws, s), create_connected_server_and_client_session(build(s)) as c:
            s.cfg.mcp_confirm = True
            # Nothing pending yet.
            assert (await c.call_tool("freefall_confirm", {"id": "abc", "approve": True})).isError
            shown = await pending(ws, c)
            for bad in ("", "abc", shown["id"].upper()):
                result = await c.call_tool("freefall_confirm", {"id": bad, "approve": True})
                assert result.isError and "no pending confirmation" in text(result)
            assert s.waiting_confirm is not None and not s.acted
            await send(ws, "confirm.reply", confirm_id=shown["id"], approved=False)
            assert "denied" in (await asyncio.wait_for(s.job, 3))[-1]

    asyncio.run(run())


def test_task_status_shows_the_step_its_task_waits_on():
    async def run():
        async with client() as (ws, s):
            a = s.tasks.add("Send the report", activate=True)
            b = s.tasks.add("Something else")
            s.waiting_confirm = dict(id="k1", summary="press return", task_id=a.id, deadline=0.0)
            got = await s.call("task_status", id=a.id)
            assert got["confirmation"] == {"id": "k1", "summary": "press return", "expires_in_s": 0.0}
            assert "confirmation" not in await s.call("task_status", id=b.id)
            assert "confirmation" not in s.describe(s.tasks.get(a.id))  # the app's schema is unchanged
            s.waiting_confirm = None

    asyncio.run(run())


def test_only_the_user_turns_it_on(monkeypatch, tmp_path):
    # A cloned repo's ./freefall.toml cannot turn it on.
    assert "mcp_confirm" in CWD_CONFIG_UNTRUSTED
    assert Config().mcp_confirm is False
    monkeypatch.setenv("FREEFALL_MCP_CONFIRM", "1")
    empty = tmp_path / "freefall.toml"
    empty.write_text("")
    assert load_config(empty).mcp_confirm is True
