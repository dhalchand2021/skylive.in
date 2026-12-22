"""Freefall MCP tools. The app is the only live input backend."""

import asyncio
import hmac
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.server import Settings
from mcp.types import ImageContent, TextContent
from starlette.responses import Response
from pydantic import BaseModel, Field

from ..config import load_config
from ..server import Session, socket_path

Mode = Literal["dry-run", "background", "drive", "guide"]

# freefall_wait_task: how often it asks the brain, and the longest one call waits.
WAIT_POLL_S = 0.5
WAIT_MAX_S = 120.0


class LocalHTTP(FastMCP):
    def streamable_http_app(self):
        token = os.environ.get("FREEFALL_MCP_TOKEN", "")
        if len(token) < 32 or not token.isascii() or not token.isprintable() or " " in token:
            raise ValueError("Set FREEFALL_MCP_TOKEN to a random token (32+ printable ASCII characters, no spaces)")
        expected = ("Bearer " + token).encode()
        app = super().streamable_http_app()

        def authenticate(next_app):
            async def handle(scope, receive, send):
                if scope["type"] == "http":
                    values = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
                    if len(values) != 1 or not hmac.compare_digest(values[0], expected):
                        return await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(
                            scope, receive, send
                        )
                await next_app(scope, receive, send)

            return handle

        app.add_middleware(authenticate)
        return app


class Decision(BaseModel):
    name: str
    kind: Literal["predicate", "choice", "score"]
    instructions: str
    options: list[str] | None = None
    levels: int | None = Field(None, ge=2, le=10)


class Bridge:
    def __init__(self):
        self.local = None

    async def close(self):
        if self.local:
            await self.local.close()
            self.local = None

    @staticmethod
    async def _open_windows(path):
        """(reader, writer, token) for the brain's loopback control port, or
        None when no brain is running (missing, stale or malformed endpoint)."""
        try:
            endpoint = json.loads(Path(path).read_text(encoding="utf-8"))
            port, token = int(endpoint["port"]), endpoint["token"]
            if not isinstance(token, str):
                return None
            async with asyncio.timeout(5):
                reader, writer = await asyncio.open_connection("127.0.0.1", port, limit=16 << 20)
        except (OSError, ValueError, KeyError, TypeError, TimeoutError):
            return None
        return reader, writer, token

    async def call(self, op, **args):
        return (await self.call_from(op, **args))[1]

    async def call_from(self, op, **args):
        """(backend, value): "app" when the running brain answered, else the
        local Session object that did. A local session that closed and was
        made again is a new backend, and its task ids start over (#1159), so
        freefall_wait_task uses this to keep to the task it started on."""
        path = socket_path(int(os.getenv("FREEFALL_PORT", "8765")))
        conn = None
        if sys.platform == "win32":
            conn = await self._open_windows(path)
        else:
            try:
                reader, writer = await asyncio.open_unix_connection(path, limit=16 << 20)
                conn = reader, writer, None
            except (FileNotFoundError, ConnectionRefusedError):
                pass
        if conn is not None:
            reader, writer, token = conn
            request = dict(op=op, **args)
            if token is not None:
                request["token"] = token
            try:
                writer.write(json.dumps(request).encode() + b"\n")
                await writer.drain()
                response = json.loads(await reader.readline())
            finally:
                writer.close()
            if token is not None and response.get("error") == "unauthorized":
                response = {}  # endpoint file from an older run: use the local session
            if "error" in response:
                raise ValueError(response["error"])
            if "value" in response:
                await self.close()
                return "app", response["value"]
        if not self.local:
            self.local = Session(load_config())
        local = self.local
        return local, await local.call(op, **args)


def build(bridge=None, host="127.0.0.1", port=8766, *, http=False):
    bridge = bridge or Bridge()

    @asynccontextmanager
    async def lifespan(server):
        try:
            yield {}
        finally:
            await bridge.close()

    # Resolve the SDK lifespan forward reference before settings validation.
    Settings.model_rebuild()
    server = LocalHTTP if http else FastMCP
    m = server(
        "freefall",
        host=host,
        port=port,
        stateless_http=http,
        lifespan=None if http else lifespan,
    )

    @m.tool()
    async def freefall_observe():
        """Return the latest JPEG, frame sequence, mode, label and task states."""
        data = await bridge.call("observe")
        jpeg = data.pop("jpeg")
        return [
            TextContent(type="text", text=json.dumps(data)),
            ImageContent(type="image", data=jpeg, mimeType="image/jpeg"),
        ]

    @m.tool()
    async def freefall_run_task(
        text: str,
        mode: Mode | None = None,
        provider: str | None = None,
        decider: str | None = None,
    ) -> dict:
        """Start a task in `mode`, or in the app's current mode (Background by default; dry-run
        without the app). Poll freefall_task_status with task_id. Drive needs explicit app consent."""
        return await bridge.call("run_task", text=text, mode=mode, provider=provider, decider=decider)

    @m.tool()
    async def freefall_task_status(id: int) -> dict:
        """Look up one task by the numeric task_id freefall_run_task returned, as `id`: its state,
        notes and outcome ("needs_input" when it ended on a question for the user,
        "completed", "stopped", or null while running). Treat the id as an opaque number. After a reconnect, a brain restart
        or an upgrade an earlier id may be unknown; then its outcome is unavailable, so check
        what actually happened before submitting the task again. An unknown id never answers
        for another task."""
        return await bridge.call("task_status", id=id)

    @m.tool()
    async def freefall_wait_task(id: int, timeout_s: float = 30.0) -> dict:
        """Wait until the task `id` from freefall_run_task ends, then return its status, as
        freefall_task_status does, plus `timed_out`. It checks about every half second for
        `timeout_s` seconds (1 to 120, default 30). If the task ends by the last check, which can
        come up to half a second after `timeout_s`, you get its result with `timed_out: false`;
        otherwise its current status with `timed_out: true`, and you can call it again on the
        same id to keep waiting. If the session that ran the task closes while waiting, the
        result is an unknown task error, never another task's result: check what happened
        before submitting it again."""
        if not isinstance(timeout_s, (int, float)) or timeout_s != timeout_s:
            raise ValueError("timeout_s must be a number of seconds, 1 to 120")
        deadline = asyncio.get_running_loop().time() + min(max(float(timeout_s), 1.0), WAIT_MAX_S)
        call_from = getattr(bridge, "call_from", None)
        pinned = None
        while True:
            if call_from is None:  # a Session handed in directly: one backend
                status = await bridge.call("task_status", id=id)
            else:
                backend, status = await call_from("task_status", id=id)
                if pinned is None:
                    pinned = backend
                elif backend is not pinned:
                    # The app or a new local session answered: its task with this
                    # id is not the one this call started waiting on (#1159).
                    raise ValueError("unknown task: the session that ran it closed while waiting")
            if status.get("outcome") is not None:
                return {**status, "timed_out": False}
            if "outcome" not in status and status.get("state") in ("done", "stopped"):
                return {**status, "timed_out": False}  # an older brain: no outcome field
            if asyncio.get_running_loop().time() >= deadline:
                return {**status, "timed_out": True}
            await asyncio.sleep(WAIT_POLL_S)

    @m.tool()
    async def freefall_status() -> dict:
        """Return the mode, the menu bar label, whether a task is running, whether the app is
        holding the screen back, and the model specs in use, plus the `providers` and `deciders`
        freefall_run_task accepts. No screenshot is taken or sent: use it before acting, and
        freefall_observe when you need the screen. With the app connected, the app's brain
        answers, so it must be new enough to have this tool too (v0.3.0 is not); an older one
        gives an error that says to update it."""
        try:
            return await bridge.call("status")
        except ValueError as exc:
            if str(exc) != "unknown operation":
                raise
            # An older brain with the app connected (public #1941): its answer is
            # the only true one, so no local fallback, which would describe
            # another session. The other tools still work with it.
            raise ValueError(
                "the running Freefall brain is older than this MCP server and has no status: "
                "update the app or the brain to the same version, or use freefall_observe"
            ) from None

    @m.tool()
    async def freefall_tasks() -> list[dict]:
        """List this session's active, queued, done and stopped tasks. Each has `outcome`:
        "needs_input" (done on a question for the user: bring it back to them), "completed",
        "stopped", or null while active or queued."""
        return await bridge.call("tasks")

    @m.tool()
    async def freefall_act(lines: list[str]) -> list[str]:
        """Run validated command lines in order through safety in the current mode. Coordinates are JPEG pixels."""
        return await bridge.call("act", lines=lines)

    @m.tool()
    async def freefall_point(instruction: str) -> list[str]:
        """Hand one short mouse step, e.g. 'Click the "Apply" button', to the pointer lane (Dexter).
        Its clicks, moves and scrolls run through safety in the current mode. Needs FREEFALL_POINTER
        and a client capturing one target app."""
        instruction = instruction.strip()
        if not instruction:
            # Otherwise the empty line reaches the command parser and comes back
            # as "invalid command batch", which names neither the tool nor the argument.
            raise ValueError("point needs an instruction, e.g. 'Click the \"Apply\" button'")
        quoted = instruction.replace("\\", "\\\\").replace('"', '\\"')
        return await bridge.call("act", lines=[f'point "{quoted}"'])

    @m.tool()
    async def freefall_decide(questions: list[Decision]) -> list[dict]:
        """Ask predicate, choice (options) or score (levels) questions about the screen without acting."""
        return await bridge.call("decide", questions=[q.model_dump() for q in questions])

    @m.tool()
    async def freefall_stop() -> dict:
        """Cancel the current task and pending commands. A fresh frame is required to resume."""
        return await bridge.call("stop")

    @m.tool()
    async def freefall_set_mode(mode: Mode) -> dict:
        """Select a supported input mode while idle. Only the app can grant drive consent."""
        return await bridge.call("set_mode", mode=mode)

    return m


def run(http):
    if not http:
        return build().run()
    host, port = http.rsplit(":", 1)
    if host != "127.0.0.1":
        raise ValueError("MCP HTTP requires 127.0.0.1")

    async def serve_http():
        # A shared local brain must survive individual stateless HTTP requests.
        bridge = Bridge()
        try:
            await build(bridge, host, int(port), http=True).run_streamable_http_async()
        finally:
            await bridge.close()

    asyncio.run(serve_http())
