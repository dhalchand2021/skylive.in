"""#2268 (candidate 2): per-task mode override never mutates session.mode."""

from __future__ import annotations

import asyncio
import json
from io import BytesIO

from PIL import Image

from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER, Session


class _FakeWS:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, msg: str) -> None:
        self.sent.append(json.loads(msg))


def _jpeg() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (128, 96), "white").save(buf, "JPEG")
    return buf.getvalue()


async def _make_session(mode: str, *, consent: bool = False) -> tuple[Session, _FakeWS]:
    ws = _FakeWS()
    cfg = Config(provider="fake:demo", decider="local", stt="off", drive_allowed=True)
    s = Session(cfg, ws=ws, owner=True)
    await s.create(
        {
            "mode": mode,
            "modes": ["dry-run", "background", "drive"],
            "target_app": "Notepad",
            "capture": "app",
            "drive_consent": consent,
            "platform": "windows",
        }
    )
    s.media(HEADER.pack(1, 0.5, 1) + _jpeg())
    await s.receive(
        json.dumps(
            {
                "type": "media.frame.meta",
                "data": {"seq": 1, "width": 128, "height": 96, "display": 1, "scale": 1.0, "changed_rect": []},
            }
        )
    )
    return s, ws


def test_run_task_dry_run_override_keeps_background_session_mode():
    async def run():
        s, ws = await _make_session("background")
        assert s.mode == "background"
        task = await s.start("show me a dry run", mode="dry-run")
        assert task["state"] == "active"
        assert s.mode == "background"
        # Answer any dry-run commands so the task completes cleanly.
        while s.job is not None and not s.job.done():
            await asyncio.sleep(0.01)
            for ev in list(ws.sent):
                if ev["type"] == "computer.commands":
                    ws.sent.remove(ev)
                    for cmd in ev["data"]["cmds"]:
                        assert cmd["mode"] == "dry-run"
                    await s.receive(
                        json.dumps(
                            {
                                "type": "computer.command.results",
                                "data": {
                                    "results": [
                                        {"cmd_id": c["cmd_id"], "ok": True, "at": 1.0} for c in ev["data"]["cmds"]
                                    ]
                                },
                            }
                        )
                    )
        await s.job
        assert s.mode == "background"

    asyncio.run(run())


def test_run_task_drive_override_never_elevates_dry_run_session(monkeypatch):
    monkeypatch.setattr(
        "freefall.server.session.get_provider",
        lambda spec, cfg: FakeProvider(['click 20 20\ndone "clicked"\n']),
    )
    monkeypatch.setattr("freefall.server.session.scripted", lambda spec: False)

    async def run():
        s, ws = await _make_session("dry-run", consent=True)
        assert s.mode == "dry-run"
        await s.start("click once", mode="drive")
        assert s.mode == "dry-run"
        seen_modes = []
        while s.job is not None and not s.job.done():
            await asyncio.sleep(0.01)
            for ev in list(ws.sent):
                if ev["type"] == "computer.commands":
                    ws.sent.remove(ev)
                    for c in ev["data"]["cmds"]:
                        seen_modes.append(c["mode"])
                    await s.receive(
                        json.dumps(
                            {
                                "type": "computer.command.results",
                                "data": {
                                    "results": [
                                        {"cmd_id": c["cmd_id"], "ok": True, "at": 1.0} for c in ev["data"]["cmds"]
                                    ]
                                },
                            }
                        )
                    )
        await s.job
        assert seen_modes == ["drive"]
        assert s.mode == "dry-run"

    asyncio.run(run())


def test_instant_command_mode_override_keeps_session_mode():
    async def run():
        s, ws = await _make_session("background")
        assert s.mode == "background"
        await s.start("scroll down", mode="dry-run")
        assert s.mode == "background"
        seen_modes = []
        while s.job is not None and not s.job.done():
            await asyncio.sleep(0.01)
            for ev in list(ws.sent):
                if ev["type"] == "computer.commands":
                    ws.sent.remove(ev)
                    for c in ev["data"]["cmds"]:
                        seen_modes.append(c["mode"])
                    await s.receive(
                        json.dumps(
                            {
                                "type": "computer.command.results",
                                "data": {
                                    "results": [
                                        {"cmd_id": c["cmd_id"], "ok": True, "at": 1.0} for c in ev["data"]["cmds"]
                                    ]
                                },
                            }
                        )
                    )
        await s.job
        assert seen_modes == ["dry-run"]
        assert s.mode == "background"

    asyncio.run(run())
