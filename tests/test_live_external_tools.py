"""External MCP tools in Live mode."""

import asyncio

import pytest


def test_config_mcp_servers_and_cwd_trust(tmp_path):
    from freefall.config import CWD_CONFIG_UNTRUSTED, Config, _apply

    assert "mcp_servers" in CWD_CONFIG_UNTRUSTED
    cfg = Config()
    _apply(cfg, {"mcp_servers": [{"name": "files", "transport": "stdio", "command": "x"}]})
    assert cfg.mcp_servers[0]["name"] == "files"
    with pytest.raises(ValueError):
        _apply(cfg, {"mcp_servers": ["nope"]})


def test_live_external_tool_needs_confirmation():
    from freefall.live.agent import LiveAgent
    from freefall.mcp_client import ExternalToolDenied

    asked = []

    class Pool:
        async def call(self, name, args, confirm=None):
            asked.append(name)
            if not await confirm(name, args, "send"):
                raise ExternalToolDenied("declined")
            return "ok"

    class S:
        async def mcp_pool(self):
            return Pool()

        async def confirm_external(self, *a):
            return False

    a = LiveAgent.__new__(LiveAgent)
    a.s = S()
    out = asyncio.run(a.tool_external("mcp__mail__send", {"to": "x"}))
    assert out["ok"] is False and "declined" in out["error"] and asked == ["mcp__mail__send"]
