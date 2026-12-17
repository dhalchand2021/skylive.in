"""Warm live session: the configured realtime provider is connected when a
Live-capable client connects, so turning Live on adopts the connection instead
of running the handshake; an unused warm session expires and closes."""

from __future__ import annotations

import asyncio

import pytest

from freefall.config import Config
from freefall.live.fake import FakeLiveBackend
from freefall.server.session import Session


def make_session(**cfg):
    values = dict(provider="fake", stt="fake:search", live_provider="fake:warm", live_warm=True, live_warm_seconds=30.0)
    values.update(cfg)
    s = Session(Config(**values))
    return s


async def create(s, capabilities=("live",)):
    await s.create({"modes": ["dry-run"], "mode": "dry-run", "capabilities": list(capabilities)})


def count_lifecycle(monkeypatch):
    calls = {"connect": [], "close": []}
    real_connect, real_close = FakeLiveBackend.connect, FakeLiveBackend.close

    async def connect(self, system, tools):
        calls["connect"].append(self)
        await real_connect(self, system, tools)

    async def close(self):
        calls["close"].append(self)
        await real_close(self)

    monkeypatch.setattr(FakeLiveBackend, "connect", connect)
    monkeypatch.setattr(FakeLiveBackend, "close", close)
    return calls


def test_live_start_adopts_the_warm_connection(monkeypatch):
    async def run():
        calls = count_lifecycle(monkeypatch)
        s = make_session()
        try:
            await create(s)
            assert s.live_warming is not None
            await s.live_warming
            assert len(calls["connect"]) == 1 and s.live_warm is not None
            warm = s.live_warm
            await s.live_start()
            assert s.live is not None and s.live.backend is warm
            assert len(calls["connect"]) == 1  # no second connect on live.start
            assert s.live_warm is None and s.live_warm_spec is None
            await s.live_stop()
            assert warm in calls["close"]
        finally:
            await s.close()

    asyncio.run(run())


def test_live_start_waits_for_a_warm_connect_in_flight(monkeypatch):
    async def run():
        gate = asyncio.Event()
        connects = []
        real_connect = FakeLiveBackend.connect

        async def connect(self, system, tools):
            connects.append(self)
            await gate.wait()
            await real_connect(self, system, tools)

        monkeypatch.setattr(FakeLiveBackend, "connect", connect)
        s = make_session()
        try:
            await create(s)
            started = asyncio.create_task(s.live_start())
            await asyncio.sleep(0.01)
            assert s.live is None and len(connects) == 1
            gate.set()
            await asyncio.wait_for(started, 2)
            assert s.live is not None and s.live.backend is connects[0]
            assert len(connects) == 1  # the in-flight warm connect was reused
        finally:
            await s.close()

    asyncio.run(run())


def test_no_warm_connection_without_the_live_capability(monkeypatch):
    async def run():
        calls = count_lifecycle(monkeypatch)
        s = make_session()
        try:
            await create(s, capabilities=("ax.query",))
            assert s.live_warming is None and s.live_warm is None
            assert calls["connect"] == []
        finally:
            await s.close()

    asyncio.run(run())


def test_an_unused_warm_session_expires_and_closes(monkeypatch):
    async def run():
        calls = count_lifecycle(monkeypatch)
        s = make_session(live_warm_seconds=0.05)
        try:
            await create(s)
            await s.live_warming
            warm = s.live_warm
            assert warm is not None
            await asyncio.sleep(0.12)
            assert s.live_warm is None and s.live_warm_spec is None
            assert warm in calls["close"]
        finally:
            await s.close()

    asyncio.run(run())


def test_starting_another_live_provider_closes_the_warm_one(monkeypatch):
    async def run():
        calls = count_lifecycle(monkeypatch)
        s = make_session()
        try:
            await create(s)
            await s.live_warming
            warm = s.live_warm
            assert warm is not None
            await s.live_start("fake:other")
            assert s.live is not None and s.live.backend.name == "fake:other"
            assert warm in calls["close"]
            assert len(calls["connect"]) == 2  # warm + the requested cold connect
        finally:
            await s.close()

    asyncio.run(run())


def test_voice_stays_local_never_warms(monkeypatch):
    async def run():
        calls = count_lifecycle(monkeypatch)
        s = make_session(stt="whisper-local", live_provider="gemini-live:gemini-live-1")
        try:
            await create(s)
            if s.live_warming is not None:
                await s.live_warming
            assert s.live_warm is None
            assert calls["connect"] == []
        finally:
            await s.close()

    asyncio.run(run())


def test_warm_live_can_be_turned_off():
    async def run():
        s = make_session(live_warm=False)
        try:
            await create(s)
            assert s.live_warming is None and s.live_warm is None
        finally:
            await s.close()

    asyncio.run(run())


def test_closing_the_session_closes_the_warm_connection(monkeypatch):
    async def run():
        calls = count_lifecycle(monkeypatch)
        s = make_session()
        await create(s)
        await s.live_warming
        warm = s.live_warm
        assert warm is not None
        await s.close()
        assert warm in calls["close"]
        assert s.live_warm is None

    asyncio.run(run())


def test_live_warm_seconds_is_validated(monkeypatch):
    from freefall.config import ConfigError, load_config

    monkeypatch.setenv("FREEFALL_LIVE_WARM_SECONDS", "-1")
    with pytest.raises(ConfigError, match="live_warm_seconds"):
        load_config(overrides={})
