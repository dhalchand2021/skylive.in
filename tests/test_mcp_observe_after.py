"""Offline tests for `freefall_act(observe_after=...)` and `freefall_observe` dimensions."""

from __future__ import annotations

import asyncio
import json
from base64 import b64decode
from io import BytesIO

from mcp.shared.memory import create_connected_server_and_client_session
from PIL import Image

from brain_host import as_brain_host
from freefall.capture.capturer import Capturer
from freefall.config import Config
from freefall.mcp import build
from freefall.platforms import local_platform
from freefall.server.session import Session
from freefall.types import DisplayGeometry, Frame


def _jpeg_bytes(color="white", size=(128, 96)):
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=70)
    return buf.getvalue()


def _patch_fake_capture(monkeypatch, size=(128, 96)):
    as_brain_host(monkeypatch, local_platform())
    display = DisplayGeometry(1, 0, 0, size[0] * 2, size[1] * 2, 1.0)
    monkeypatch.setattr("freefall.capture.displays.pick_display", lambda _: display)
    monkeypatch.setattr("freefall.capture.backends.make_backend", lambda *_: None)

    def fake_start(self):
        self.ring.push(
            Frame(_jpeg_bytes("white", size), size[0], size[1], self.clock.now(), display=display, changed=True)
        )
        return self

    monkeypatch.setattr(Capturer, "start", fake_start)
    return display


def test_observe_reports_frame_dimensions(monkeypatch):
    _patch_fake_capture(monkeypatch, size=(160, 100))

    async def run():
        session = Session(Config(provider="fake", decider="local"))
        async with create_connected_server_and_client_session(build(session)) as c:
            obs = await c.call_tool("freefall_observe", {})
            assert not obs.isError
            meta = json.loads(obs.content[0].text)
            assert meta["width"] == 160
            assert meta["height"] == 100
            assert obs.content[1].mimeType == "image/jpeg"
        await session.close()

    asyncio.run(run())


def test_act_default_keeps_string_list_response(monkeypatch):
    _patch_fake_capture(monkeypatch)

    async def run():
        session = Session(Config(provider="fake", decider="local"))
        async with create_connected_server_and_client_session(build(session)) as c:
            res = await c.call_tool("freefall_act", {"lines": ["wait 1"]})
            assert not res.isError
            # Default observe_after=False keeps the existing list[str] contract.
            assert all(c_item.type == "text" for c_item in res.content)
            assert "wait 1" in res.content[0].text
        await session.close()

    asyncio.run(run())


def test_act_observe_after_in_dry_run_returns_frame_without_waiting(monkeypatch):
    _patch_fake_capture(monkeypatch, size=(128, 96))

    async def run():
        session = Session(Config(provider="fake", decider="local"))
        async with create_connected_server_and_client_session(build(session)) as c:
            res = await c.call_tool(
                "freefall_act",
                {"lines": ["click 64 48"], "observe_after": True, "wait_ms": 500},
            )
            assert not res.isError
            meta = json.loads(res.content[0].text)
            assert meta["mode"] == "dry-run"
            assert meta["width"] == 128
            assert meta["height"] == 96
            assert meta["changed"] is False
            assert meta["results"]
            assert res.content[1].mimeType == "image/jpeg"
            with Image.open(BytesIO(b64decode(res.content[1].data))) as img:
                assert img.size == (128, 96)
        await session.close()

    asyncio.run(run())


def test_act_observe_after_waits_for_changed_frame(monkeypatch):
    display = _patch_fake_capture(monkeypatch, size=(128, 96))

    async def run():
        session = Session(Config(provider="fake", decider="local"))
        # Simulate an active non-dry-run mode with a dry-run sink so no real input is sent.
        session.mode = "background"
        session.modes = {"dry-run", "background"}

        async def push_later():
            await asyncio.sleep(0.05)
            session.ring.push(
                Frame(_jpeg_bytes("blue", (128, 96)), 128, 96, session.clock.now() + 0.1, display=display, changed=True)
            )

        async with create_connected_server_and_client_session(build(session)) as c:
            await c.call_tool("freefall_observe", {})
            before_seq = session.ring.seq
            task = asyncio.create_task(push_later())
            res = await c.call_tool(
                "freefall_act",
                {"lines": ["wait 1"], "observe_after": True, "wait_ms": 1000},
            )
            await task
            assert not res.isError
            meta = json.loads(res.content[0].text)
            assert meta["changed"] is True
            assert meta["seq"] > before_seq
            assert meta["width"] == 128 and meta["height"] == 96
            assert res.content[1].mimeType == "image/jpeg"
        await session.close()

    asyncio.run(run())
