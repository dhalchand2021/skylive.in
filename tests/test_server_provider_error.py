"""A provider error while handling one event must not end the session.

Issue #119: a provider error raised from an event handler (ProviderError is a
RuntimeError) used to escape Hub.websocket's fixed exception tuple, so
websockets closed the whole connection without an error event and the app saw
a disconnect. Upstream main now reports a failed `live.start` as `live.state`
by itself (LiveStartError); the Hub catch still guards every other event.
"""

import asyncio
import json

from ws_test_server import socket_dir, ws_connection

from freefall.config import Config
from freefall.providers.base import ProviderError
from freefall.server import Hub
from freefall.server.session import Session


async def send(ws, kind, **data):
    await ws.send(json.dumps({"type": kind, "data": data}))


async def until(ws, kind, **fields):
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            data = event["data"]
            if event["type"] == kind and fields.items() <= data.items():
                return data


def test_a_provider_error_in_an_event_is_reported_and_the_session_survives(monkeypatch):
    async def boom(self, msg):
        raise ProviderError("provider went away")

    monkeypatch.setattr(Session, "receive", boom)

    async def run():
        hub = Hub(Config(provider="fake", decider="fake", stt="fake:search"))
        with socket_dir() as tmp:
            async with ws_connection(hub.websocket, tmp + "/ws") as ws:
                await send(ws, "session.create", mode="dry-run", modes=["dry-run"])
                await until(ws, "session.created")
                await send(ws, "live.stop")
                data = await until(ws, "error", code="provider")
                assert "provider went away" in data["message"]
                # Neither the connection nor the session is gone.
                await asyncio.wait_for(ws.ping(), 2)
                assert len(hub.sessions) == 1

    asyncio.run(run())
