"""A brain stand-in that checks the owner proof as the real brain does, and
in Drive mode clicks once and ends the task.

Reads the owner token from FREEFALL_OWNER_TOKEN, prints `PORT <n>`, serves on
loopback until stdin closes. Uses `freefall.server.owner_proof` from the brain
package (the brain's venv has it), so the HMAC is the brain's own.
"""

import asyncio
import json
import os
import sys
from websockets.asyncio.server import serve
from freefall.server import OWNER_APP_ROLE, OWNER_BRAIN_ROLE, owner_proof

TOKEN = os.environ.pop("FREEFALL_OWNER_TOKEN", "")


def env(kind, data):
    return json.dumps({"type": kind, "id": "e", "session": "s1", "ts": 0, "data": data})


async def h(ws):
    try:
        async for m in ws:
            if not isinstance(m, str):
                continue
            t = json.loads(m)
            d = t.get("data", {})
            if t["type"] == "session.create":
                nonce, proof = d.get("owner_nonce"), d.get("owner_proof")
                ok = bool(TOKEN) and isinstance(nonce, str) and proof == owner_proof(TOKEN, OWNER_APP_ROLE, nonce)
                if not ok:
                    await ws.close(1008, "this brain serves only the app that started it")
                    return
                drive = d.get("mode") == "drive" and d.get("drive_consent") is True
                ws.drive = drive
                await ws.send(
                    env(
                        "session.created",
                        {"session": "s1", "brain": "stub", "owner_proof": owner_proof(TOKEN, OWNER_BRAIN_ROLE, nonce)},
                    )
                )
            elif t["type"] == "input.text.append":
                mode = "drive" if getattr(ws, "drive", False) else "dry-run"
                await ws.send(
                    env(
                        "computer.commands",
                        {
                            "cmds": [
                                {"cmd_id": "c1", "line": "click 100 100", "frame_seq": 1, "mode": mode},
                                {"cmd_id": "c2", "line": "press escape", "frame_seq": 1, "mode": mode},
                            ]
                        },
                    )
                )
                await asyncio.sleep(0.5)
                await ws.send(env("task.updated", {"task_id": 1, "state": "done", "title": "click"}))
    except Exception:
        pass


async def main():
    async with serve(h, "127.0.0.1", 0, origins=[None]) as s:
        print("PORT", s.sockets[0].getsockname()[1], flush=True)
        await asyncio.get_running_loop().run_in_executor(None, sys.stdin.read)


asyncio.run(main())
