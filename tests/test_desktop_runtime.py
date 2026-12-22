"""Desktop timeline events use acknowledgements from the native client."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from clients.windows.desktop.runtime import DesktopSession, Request


def test_invalid_desktop_request_ends_capture():
    async def check():
        spec = Request("hi")
        socket = AsyncMock()
        events = []
        session = DesktopSession(spec.config(), socket, request_spec=spec, notify=lambda k, v: events.append((k, v)))
        try:
            await session.emit("error", code="bad_event", message="Invalid event or busy session")
            assert events[0][1]["code"] == "bad_event"
            socket.send.assert_awaited_once()
            socket.close.assert_awaited_once_with(1008, "invalid desktop request")
        finally:
            await session.close()

    asyncio.run(check())


@pytest.mark.parametrize("cancelled", [False, True])
def test_desktop_releases_providers_before_loop_exit(monkeypatch, cancelled):
    from clients.windows.desktop import runtime

    async def check():
        close_codex = AsyncMock()
        close_http = AsyncMock()
        monkeypatch.setattr(runtime.chatgpt, "close_all", close_codex)
        monkeypatch.setattr(runtime, "aclose_all", close_http)
        # Replace the native client before launch. The ephemeral server is loopback only.
        process = AsyncMock()
        process.returncode = 0
        process.communicate.return_value = (b"", b"")
        if cancelled:
            process.communicate.side_effect = asyncio.CancelledError
        monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
        monkeypatch.setattr(runtime.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
        spec = Request("hi")
        run = runtime.run_client(__file__, spec, spec.config(), lambda k, v: None)
        if cancelled:
            with pytest.raises(asyncio.CancelledError):
                await run
        else:
            await run
        close_codex.assert_awaited_once()
        close_http.assert_awaited_once()

    asyncio.run(check())


@pytest.mark.parametrize(
    "reply, expected",
    [
        ({"ok": True, "at": 42}, {"ok": True, "error": ""}),
        ({"ok": False, "error": "blocked"}, {"ok": False, "error": "blocked"}),
        (None, {"ok": False, "error": "no acknowledgement"}),
    ],
)
def test_activity_matches_command_reply(reply, expected):
    async def check():
        events = []
        spec = Request("hi", provider="ollama:model")
        session = DesktopSession(spec.config(), request_spec=spec, notify=lambda k, v: events.append((k, v)))
        session.cmd_id = "c_1"
        item = {"cmd_id": session.cmd_id, "line": "click 20 40"}
        try:
            task = asyncio.create_task(
                session.request(session.cmd_id, "computer.commands", 1 if reply else 0, cmds=[item])
            )
            await asyncio.sleep(0)
            if reply:
                results = [{"cmd_id": "old", "ok": False}, {"cmd_id": session.cmd_id, **reply}]
                await session.receive(json.dumps({"type": "computer.command.results", "data": {"results": results}}))
                assert await task == results[1]
            else:
                assert await task is None
            assert events == [
                ("activity", item),
                ("action", item["line"]),
                ("result", {"cmd_id": session.cmd_id, **expected}),
            ]
        finally:
            await session.close()

    asyncio.run(check())
