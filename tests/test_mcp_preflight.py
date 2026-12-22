import asyncio
import json
from unittest.mock import AsyncMock

from mcp.shared.memory import create_connected_server_and_client_session

from freefall.mcp import build


def test_preflight_never_reaches_brain_and_does_not_echo_commands():
    async def run():
        bridge = AsyncMock()
        async with create_connected_server_and_client_session(build(bridge)) as client:
            args = {
                "width": 100,
                "height": 80,
                "lines": ['type "PRIVATE"', "click 99 79", "click 100 80", "nope PRIVATE", "wait 1\nclick 0 0"],
            }
            result = await client.call_tool("freefall_check_lines", args)
            assert not result.isError
            report = json.loads(result.content[0].text)
            assert report["invalid_lines"] == [3, 4, 5]
            assert report["verbs"] == ["type", "click", None, None, None]
            assert "PRIVATE" not in str(result)
            args["lines"] = ["click 1 1", "press enter"]
            good = await client.call_tool("freefall_check_lines", args)
            assert json.loads(good.content[0].text)["invalid_lines"] == []
            for invalid in [{"width": 0}, {"lines": []}, {"lines": ["click 1 1"] * 101}, {"lines": ["x" * 5000]}]:
                assert (await client.call_tool("freefall_check_lines", args | invalid)).isError
        bridge.call.assert_not_called()

    asyncio.run(run())
