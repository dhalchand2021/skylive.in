import asyncio
import base64
from io import BytesIO

from PIL import Image

from freefall.commands import parse_line
from freefall.providers.fake import FakeProvider
from freefall.server.dispatch import detail_frame
from freefall.types import Frame
from test_server import ack, client, frame, send, until


def payload(size):
    buf = BytesIO()
    Image.new("RGB", size, "green").save(buf, "JPEG")
    return {"detail_jpeg": base64.b64encode(buf.getvalue()).decode()}


def test_detail_validation():
    shot = Frame(b"", 128, 96, 2)
    cmd = parse_line("inspect 12 15 40 20")
    for invalid in (None, {}, {"detail_jpeg": "bad!"}, payload((30, 15)), payload((2000, 1000)), payload((80, 80))):
        assert detail_frame(invalid, cmd, shot) is None
    result = detail_frame(payload((400, 200)), cmd, shot)
    assert result.width == 400 and result.height == 200
    assert "(12, 15, 52, 35)" in result.label


def test_fresh_detail_replaces_crop_and_preserves_overview(monkeypatch):
    planner = FakeProvider(script=["inspect 12 15 40 20\n", 'done "read"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async def run():
        desktop = dict(width_pt=1280, height_pt=960, origin=[0, 0], scale=1)
        async with client(
            displays=[dict(id=0, **desktop), dict(id=1, **desktop)], capabilities=["overview.detail"]
        ) as (ws, s):
            await ws.send(frame(18))
            await send(ws, "media.frame.meta", seq=18, display=0)
            await send(ws, "input.text.append", text="read this label")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["detail"] is True
            await send(
                ws,
                "computer.command.results",
                results=[dict(cmd_id=c["cmd_id"], ok=True, observed=payload((400, 200)))],
            )
            done = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, done)
            await until(ws, "task.updated", state="done")
            context = planner.calls[1]["messages"][1].content
            assert "fresh close-up of overview pixels (12, 15, 52, 35) at 400x200" in context
            assert "for screen coordinates" in context

    asyncio.run(run())
