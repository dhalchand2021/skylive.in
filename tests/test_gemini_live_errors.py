"""Gemini Live server messages carry whatever the endpoint sent. The `error`
field was read as an object (`msg["error"].get("status")`) in the setup path and
in `receive_turn`, so an error delivered as a string or a list was an
AttributeError out of connect() or out of the turn, where the caller expects a
ProviderError it can show. An inline audio part that is not base64 ended the
turn the same way."""

import asyncio
import json

import pytest

from freefall.providers.base import ProviderError
from freefall.providers.gemini_live import GeminiLiveSession, error_status


class FakeWS:
    """A socket that hands out the frames it was given, in order."""

    def __init__(self, frames):
        self.frames = list(frames)

    async def recv(self):
        return self.frames.pop(0)


def _session(*frames, **kw):
    session = GeminiLiveSession(model="gemini-4-live", api_key="k", **kw)
    session._ws = FakeWS([json.dumps(f) if isinstance(f, dict) else f for f in frames])
    return session


def test_a_setup_error_that_is_a_string_is_a_provider_error():
    session = _session({"error": "quota exceeded for this key"})
    with pytest.raises(ProviderError) as exc:
        asyncio.run(session._await_setup_complete())
    assert "quota exceeded" in str(exc.value)


def test_a_setup_error_that_is_a_list_is_a_provider_error():
    session = _session({"error": [{"code": 429}]})
    with pytest.raises(ProviderError):
        asyncio.run(session._await_setup_complete())


def test_an_error_during_a_turn_that_is_a_string_is_a_provider_error():
    session = _session({"error": "server overloaded"})

    async def go():
        return [delta async for delta in session.receive_turn()]

    with pytest.raises(ProviderError) as exc:
        asyncio.run(go())
    assert "server overloaded" in str(exc.value)


def test_an_error_object_still_reports_its_status():
    session = _session({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED"}})
    with pytest.raises(ProviderError) as exc:
        asyncio.run(session._await_setup_complete())
    assert "RESOURCE_EXHAUSTED" in str(exc.value)


def test_error_status_caps_the_server_text():
    assert error_status({"error": "x" * 5000}) == "x" * 200
    assert error_status({"error": None}) == "unknown"
    assert error_status({}) == "unknown"


def test_an_inline_audio_part_that_is_not_base64_is_skipped():
    heard = []
    session = _session(
        {
            "serverContent": {
                "modelTurn": {"parts": [{"inlineData": {"data": "not base64!"}}, {"text": "still here"}]},
                "turnComplete": True,
            }
        },
        on_audio=heard.append,
    )

    async def go():
        return [delta async for delta in session.receive_turn()]

    assert asyncio.run(go()) == ["still here"]
    assert heard == []
