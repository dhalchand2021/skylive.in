"""A brain stand-in that plays one task: labels, two drawings, a confirmation.

Prints `PORT <n>` and serves on loopback until stdin closes. Used by the bridge
tests and for trying the overlay by hand (FREEFALL_BRAIN_URL=ws://127.0.0.1:<n>/v1/session).
It needs `websockets` (the brain's venv has it).
"""

import asyncio
import json
import sys
from websockets.asyncio.server import serve


def env(kind, data):
    return json.dumps({"type": kind, "id": "e", "session": "s1", "ts": 0, "data": data})


async def h(ws):
    try:
        async for m in ws:
            if not isinstance(m, str):
                continue
            t = json.loads(m)
            if t["type"] == "session.create":
                await ws.send(env("session.created", {"session": "s1", "brain": "stub"}))
            elif t["type"] == "input.text.append":
                await ws.send(env("computer.label.updated", {"label": "Thinking"}))
                await ws.send(env("computer.label.updated", {"label": "Working"}))
                await ws.send(
                    env(
                        "computer.commands",
                        {
                            "cmds": [
                                {"cmd_id": "c1", "line": 'circle 100 200 30 "here"', "frame_seq": 1, "mode": "dry-run"},
                                {"cmd_id": "c2", "line": "arrow 10 10 110 60", "frame_seq": 1, "mode": "dry-run"},
                            ]
                        },
                    )
                )
                await ws.send(
                    env(
                        "confirm.request",
                        {"confirm_id": "k1", "cmd_id": "c3", "summary": "press return (send)", "countdown_s": 30},
                    )
                )
            elif t["type"] == "confirm.reply":
                ok = t["data"]["approved"]
                await ws.send(env("say", {"text": "approved" if ok else "denied"}))
                await ws.send(env("task.updated", {"task_id": 1, "state": "done", "title": "t"}))
    except Exception:
        pass


async def main():
    async with serve(h, "127.0.0.1", 0, origins=[None]) as s:
        print("PORT", s.sockets[0].getsockname()[1], flush=True)
        await asyncio.get_running_loop().run_in_executor(None, sys.stdin.read)


asyncio.run(main())
