"""public #1982: on Linux the Background client refuses every pointer and key
line (BACKGROUND_REFUSAL), so an instant plan could never run - "type hello"
planned `type "hello"` at coordinates, the client refused it, and the task
stopped without the planner ever seeing the text.

The instant path is skipped for Linux Background sessions; the text reaches
the planner, which sees the element table and can use type #N / press #N.
"""

import asyncio

from test_server import client, send, until


async def _until(ws, kind, **fields):
    import json

    while True:
        msg = json.loads(await asyncio.wait_for(ws.recv(), 10))
        if msg["type"] == "error" and kind != "error":
            raise AssertionError(f"unexpected error: {msg['data']}")
        if msg["type"] == kind and fields.items() <= msg["data"].items():
            return msg["data"]
        if msg["type"] == "computer.commands" and kind != "computer.commands":
            raise AssertionError(f"instant plan ran anyway: {msg['data']}")


def test_linux_background_sends_the_text_to_the_planner_not_the_instant_path():
    async def run():
        async with client("background", platform="linux") as (ws, s):
            await send(ws, "input.text.append", text="type hello")
            # The scripted test model refuses Background: reaching that gate
            # proves the instant plan was skipped (the fake planner is what
            # runs next for a real provider).
            err = await _until(ws, "error")
            assert err["code"] == "dry_run_only", err

    asyncio.run(run())


def test_other_platforms_keep_the_instant_path_in_background(monkeypatch):
    from brain_host import as_brain_host

    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background", platform="macos") as (ws, s):
            await send(ws, "input.text.append", text="type hello")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'type "hello"' and c["mode"] == "background"

    asyncio.run(run())
