"""Cleartext local realtime servers: an http:// base URL must become ws:// and
connect without a TLS context. config.check_base_url allows http:// to a
loopback host, but the realtime backends kept the http scheme and always passed
an SSL context, so websockets rejected the connection before dialing.
"""

import asyncio
import json

from websockets.asyncio.server import serve

from freefall.live.openai import OpenAIRealtimeBackend
from freefall.live.qwen import QwenOmniBackend
from freefall.providers.openai_realtime import OpenAIRealtime


def test_live_backends_map_http_to_ws():
    assert OpenAIRealtimeBackend(api_key="k", base_url="http://127.0.0.1:8765/v1").url() == (
        "ws://127.0.0.1:8765/v1/realtime?model=gpt-realtime-2.1"
    )
    assert QwenOmniBackend(
        "qwen3.8-omni-flash-realtime", api_key="k", base_url="http://127.0.0.1:8765/api-ws/v1"
    ).url() == ("ws://127.0.0.1:8765/api-ws/v1/realtime?model=qwen3.8-omni-flash-realtime")
    # https still gets a secure WebSocket.
    assert OpenAIRealtimeBackend(api_key="k", base_url="https://api.openai.com/v1").url() == (
        "wss://api.openai.com/v1/realtime?model=gpt-realtime-2.1"
    )


def test_live_backend_connects_to_a_cleartext_local_server():
    async def scenario():
        async def handler(ws):
            await ws.wait_closed()

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            backend = OpenAIRealtimeBackend(api_key="k", base_url=f"http://127.0.0.1:{port}/v1")
            await backend.connect("sys", [])
            try:
                assert backend._ws is not None
            finally:
                await backend.close()

    asyncio.run(scenario())


def test_planner_realtime_streams_from_a_cleartext_local_server():
    async def scenario():
        async def handler(ws):
            async for raw in ws:
                if json.loads(raw).get("type") == "response.create":
                    await ws.send(json.dumps({"type": "response.done", "response": {"status": "completed"}}))
                    return

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            provider = OpenAIRealtime(api_key="k", base_url=f"http://127.0.0.1:{port}/v1")
            chunks = [chunk async for chunk in provider.stream([])]
            assert chunks == []

    asyncio.run(scenario())
