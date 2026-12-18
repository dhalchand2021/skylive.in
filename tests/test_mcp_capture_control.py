"""Tests for MCP capture/display inspection and dynamic capture switching."""

import asyncio
import json
from io import BytesIO

import pytest
from PIL import Image

import freefall.config as config_mod
from freefall.config import CWD_CONFIG_UNTRUSTED, Config, load_config
from freefall.mcp import build
from freefall.server.session import HEADER, Session


class FakeWS:
    def __init__(self):
        self.text: list[dict] = []
        self.queue: asyncio.Queue = asyncio.Queue()

    async def send(self, msg):
        if isinstance(msg, str):
            event = json.loads(msg)
            self.text.append(event)
            await self.queue.put(event)


def jpeg(w=128, h=96, color="white") -> bytes:
    buf = BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


def test_cwd_config_cannot_enable_mcp_capture_control(tmp_path, monkeypatch):
    assert "mcp_capture_control" in CWD_CONFIG_UNTRUSTED
    assert "allowed_capture_apps" in CWD_CONFIG_UNTRUSTED
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    monkeypatch.delenv("FREEFALL_MCP_CAPTURE_CONTROL", raising=False)
    monkeypatch.delenv("FREEFALL_ALLOWED_CAPTURE_APPS", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "freefall.toml").write_text(
        'mcp_capture_control = true\nallowed_capture_apps = ["Google Chrome"]\n',
        encoding="utf-8",
    )
    cfg = load_config()
    assert cfg.mcp_capture_control is False
    assert cfg.allowed_capture_apps == []


def test_explicit_config_enables_mcp_capture_control(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(
        'mcp_capture_control = true\nallowed_capture_apps = ["Google Chrome", "Safari"]\n',
        encoding="utf-8",
    )
    cfg = load_config(path=p)
    assert cfg.mcp_capture_control is True
    assert cfg.allowed_capture_apps == ["Google Chrome", "Safari"]


def test_set_capture_refused_when_disabled():
    async def run():
        ws = FakeWS()
        s = Session(Config(mcp_capture_control=False), ws)
        await s.create(
            {
                "displays": [{"id": 1, "width_pt": 1512, "height_pt": 982, "scale": 2.0, "origin": [0, 0]}],
                "modes": ["dry-run", "background"],
                "mode": "background",
                "capabilities": ["ax.query", "capture.control"],
            }
        )
        with pytest.raises(ValueError, match="capture switching is disabled"):
            await s.call("set_capture", capture_mode="app", target_app="Google Chrome")
        await s.close()

    asyncio.run(run())


def test_set_capture_enforces_allowed_capture_apps():
    async def run():
        ws = FakeWS()
        s = Session(Config(mcp_capture_control=True, allowed_capture_apps=["Safari"]), ws)
        await s.create(
            {
                "displays": [{"id": 1, "width_pt": 1512, "height_pt": 982, "scale": 2.0, "origin": [0, 0]}],
                "modes": ["dry-run", "background"],
                "mode": "background",
                "capabilities": ["ax.query", "capture.control"],
            }
        )
        with pytest.raises(ValueError, match="not in allowed_capture_apps"):
            await s.call("set_capture", capture_mode="app", target_app="Google Chrome")
        await s.close()

    asyncio.run(run())


def test_list_displays_and_set_capture_roundtrip():
    async def run():
        ws = FakeWS()
        s = Session(Config(mcp_capture_control=True), ws)
        await s.create(
            {
                "displays": [
                    {"id": 1, "width_pt": 1512, "height_pt": 982, "scale": 2.0, "origin": [0, 0]},
                    {"id": 5, "width_pt": 2560, "height_pt": 1440, "scale": 2.0, "origin": [1512, -1440]},
                ],
                "modes": ["dry-run", "background"],
                "mode": "background",
                "capabilities": ["ax.query", "capture.control"],
            }
        )
        s.media(HEADER.pack(1, 0.5, 1) + jpeg())

        async def client_responder():
            while True:
                ev = await ws.queue.get()
                if ev["type"] == "capture.list":
                    await s.receive(
                        json.dumps(
                            {
                                "type": "capture.result",
                                "data": {
                                    "query_id": ev["data"]["query_id"],
                                    "ok": True,
                                    "capture_mode": s.capture_mode,
                                    "target_app": s.target_app,
                                    "display_id": 1,
                                    "off_space": False,
                                    "displays": list(s.displays.values()),
                                    "windows": [
                                        {
                                            "app": "Google Chrome",
                                            "title": "Project Docs",
                                            "display_id": 5,
                                            "on_screen": False,
                                            "width_pt": 2560,
                                            "height_pt": 1352,
                                        }
                                    ],
                                },
                            }
                        )
                    )
                elif ev["type"] == "capture.set":
                    req = ev["data"]
                    await s.receive(
                        json.dumps(
                            {
                                "type": "capture.result",
                                "data": {
                                    "query_id": req["query_id"],
                                    "ok": True,
                                    "capture_mode": req["capture_mode"],
                                    "target_app": req.get("target_app"),
                                    "display_id": 5,
                                    "off_space": True,
                                    "window_title": "Project Docs",
                                },
                            }
                        )
                    )
                    # Deliver a fresh post-switch frame.
                    s.media(HEADER.pack(1, 1.0, 2) + jpeg(color="blue"))
                    return

        responder = asyncio.create_task(client_responder())
        listed = await s.call("list_displays")
        assert len(listed["displays"]) == 2
        assert listed["windows"][0]["app"] == "Google Chrome"
        assert listed["windows"][0]["on_screen"] is False
        assert listed["mcp_capture_control"] is True

        switched = await s.call(
            "set_capture",
            capture_mode="app",
            target_app="Google Chrome",
            window_title="Project Docs",
        )
        await responder
        assert switched == {
            "ok": True,
            "capture_mode": "app",
            "target_app": "Google Chrome",
            "display_id": 5,
            "off_space": True,
            "window_title": "Project Docs",
            "frame_seq": 2,
        }
        assert s.capture_mode == "app"
        assert s.target_app == "Google Chrome"
        assert s.display == 5

        obs = await s.call("observe")
        assert obs["capture_mode"] == "app"
        assert obs["target_app"] == "Google Chrome"
        assert obs["display_id"] == 5
        assert obs["seq"] == 2
        await s.close()

    asyncio.run(run())


def test_mcp_exposes_capture_tools():
    class DummyBridge:
        async def call(self, op, **args):
            return {"op": op, "args": args}

        async def close(self):
            pass

    server = build(DummyBridge())
    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert "freefall_list_displays" in names
    assert "freefall_set_capture" in names
