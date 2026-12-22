"""session.create.api: protocol major version negotiation.

Absent means 1 (older clients). A mismatch gets an error event and close
code 4005 before a session exists.
"""

import asyncio
import json

import pytest
from websockets.exceptions import ConnectionClosed

from freefall.config import Config
from freefall.server import Hub, PROTOCOL_API, api_mismatch

from test_server import send
from ws_test_server import socket_dir, ws_connection


def test_api_mismatch_reads_the_versions():
    assert PROTOCOL_API == 1
    assert api_mismatch({}) is None
    assert api_mismatch({"api": 1}) is None
    code, message = api_mismatch({"api": 2})
    assert code == "server_outdated" and "2" in message and "1" in message
    # A value below the minimum is invalid rather than a negotiation answer.
    with pytest.raises(ValueError):
        api_mismatch({"api": 0})
    with pytest.raises(ValueError):
        api_mismatch({"api": "1"})
    with pytest.raises(ValueError):
        api_mismatch({"api": True})


def test_a_client_older_than_the_brain_is_told_so():
    assert api_mismatch({"api": 1}) is None
    # simulate a future brain by comparing through a monkeypatched constant
    # (the helper reads the module constant at call time)
    import freefall.server as server

    old = server.PROTOCOL_API
    try:
        server.PROTOCOL_API = 2
        assert server.api_mismatch({"api": 1})[0] == "client_outdated"
        assert server.api_mismatch({"api": 2}) is None
    finally:
        server.PROTOCOL_API = old


def test_a_future_client_gets_the_server_outdated_error_before_a_session():
    async def run():
        hub = Hub(Config(provider="fake", decider="local"))
        with socket_dir() as tmp:
            async with ws_connection(hub.websocket, tmp + "/ws") as ws:
                await send(ws, "session.create", mode="dry-run", modes=["dry-run"], api=2)
                event = json.loads(await ws.recv())
                assert event["type"] == "error"
                assert event["data"]["code"] == "server_outdated"
                assert "protocol" in event["data"]["message"]
                with pytest.raises(ConnectionClosed) as closed:
                    await ws.recv()
                assert closed.value.rcvd is not None and closed.value.rcvd.code == 4005
        assert not hub.sessions

    asyncio.run(run())
