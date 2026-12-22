"""The MCP caller can require an app even for reads and dry runs."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from freefall import cli, mcp
from ws_test_server import socket_dir


@pytest.mark.parametrize("http", [[], ["--http", "127.0.0.1:8766"]])
@pytest.mark.parametrize("flags", [[], ["--require-app"]])
def test_cli_passes_policy_to_both_transports(monkeypatch, http, flags):
    server = Mock(run_streamable_http_async=AsyncMock())
    build = Mock(return_value=server)
    monkeypatch.setattr(mcp, "build", build)
    assert cli.main(["mcp", *http, *flags]) == 0
    assert build.call_args.args[0].require_app is bool(flags)


def test_missing_brain_returns_tool_errors_without_starting_a_local_session(monkeypatch):
    async def run():
        with socket_dir() as tmp:
            monkeypatch.setattr(mcp, "socket_path", lambda _: Path(tmp) / "absent")
            monkeypatch.setattr(mcp, "load_config", lambda: pytest.fail("attempted local fallback"))
            server = mcp.build(mcp.Bridge(require_app=True))
            async with create_connected_server_and_client_session(server) as client:
                for tool in ("freefall_observe", "freefall_tasks"):
                    result = await client.call_tool(tool, {})
                    assert result.isError
                    assert "--require-app" in result.content[0].text

    asyncio.run(run())


def test_require_app_rechecks_each_call_and_preserves_brain_errors(monkeypatch):
    async def run():
        # Simulate the Windows control channel so we can also exercise a stale endpoint token.
        monkeypatch.setattr(mcp, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(mcp, "socket_path", lambda _: "unused")
        monkeypatch.setattr(mcp, "load_config", lambda: pytest.fail("attempted local fallback"))
        reader = asyncio.StreamReader()
        writer = Mock(drain=AsyncMock())
        bridge = mcp.Bridge(require_app=True)
        monkeypatch.setattr(bridge, "_open_windows", AsyncMock(return_value=(reader, writer, "test")))
        for reply in (b'{"offline":true}', b'{"value":[]}', b'{"error":"unauthorized"}', b'{"error":"busy"}'):
            reader.feed_data(reply + b"\n")
        with pytest.raises(ValueError, match="--require-app"):
            await bridge.call("run_task", text="describe the window", mode="dry-run")
        assert await bridge.call("tasks") == []
        with pytest.raises(ValueError, match="--require-app"):
            await bridge.call("observe")
        with pytest.raises(ValueError, match="busy"):
            await bridge.call("tasks")
        assert bridge.local is None

    asyncio.run(run())
