"""A still page must report both the scroll error and the terminal state."""

import asyncio
import json

import pytest
from websockets.asyncio.client import ClientConnection

from everyday_cases import STILL_PAGE
from test_everyday_requests import run_case


@pytest.mark.parametrize("late", ["error", "stopped"])
def test_still_page_reads_both_events_when_one_arrives_late(monkeypatch, late):
    reason = "nothing on screen moved"
    recv = ClientConnection.recv
    delayed = False

    async def receive(client, *args, **kwargs):
        nonlocal delayed
        raw = await recv(client, *args, **kwargs)
        if delayed or not isinstance(raw, str):
            return raw
        event = json.loads(raw)
        data = event["data"]
        if late == "error":
            match = event["type"] == "error" and reason in data["message"]
        else:
            match = event["type"] == "task.updated" and data["title"] == STILL_PAGE.text and data["state"] == "stopped"
        if match:
            # Hold this delivery past the old 50 ms receive poll, after the socket has the message.
            await asyncio.sleep(0.1)
            delayed = True
        return raw

    monkeypatch.setattr(ClientConnection, "recv", receive)
    _, outcome = asyncio.run(run_case(STILL_PAGE, monkeypatch))

    assert any(reason in error for error in outcome.errors)
    assert outcome.state == "stopped"
    assert delayed
