"""Live must see a status change even when both colors have the same luminance."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from freefall.live.agent import LiveAgent, diff_box
from freefall.live.fake import FakeLiveBackend
from freefall.types import Frame


def indicator(color, seq):
    image = Image.new("RGB", (1280, 720), "white")
    image.paste(color, (400, 336, 448, 368))
    buf = BytesIO()
    image.save(buf, "JPEG", quality=85)
    return Frame(buf.getvalue(), image.width, image.height, 0.0, seq=seq)


@pytest.mark.parametrize("crops", [False, True])
def test_live_sends_a_red_to_green_change_once(crops):
    async def run():
        # Both colors decode to 76 in grayscale. Send the green frame twice.
        red = indicator("#ff0000", 1)
        green = indicator("#008200", 2)
        repeat = indicator("#008200", 3)
        ring = SimpleNamespace(newest=iter([red, green, repeat]).__next__)
        ring.wait_for = AsyncMock(side_effect=[red, green, repeat, asyncio.CancelledError()])
        backend = FakeLiveBackend()
        backend.prefers_crops = crops
        backend.send_frame = AsyncMock(return_value=True)
        agent = LiveAgent(SimpleNamespace(ring=ring), backend, None, None)
        agent.frame_gap = lambda: 0
        with pytest.raises(asyncio.CancelledError):
            await agent._frames()
        sent = [call.args[0] for call in backend.send_frame.await_args_list]
        assert [f.seq for f in sent] == [1, 2]
        assert agent.metrics.frames_skipped == 1
        update = sent[1]
        x, y, w, h = update.meta.get("crop", [0, 0, update.width, update.height])
        if crops:
            assert w < 1280 and h < 720
            assert x <= 400 and y <= 336 and x + w >= 448 and y + h >= 368
        else:
            assert update.jpeg == green.jpeg
        with Image.open(BytesIO(update.jpeg)) as image:
            r, g, _ = image.getpixel((424 - x, 352 - y))
            assert g > r

    asyncio.run(run())


def test_color_change_at_edge_stays_inside_an_odd_sized_frame():
    old = Image.new("RGB", (1365, 767), "red")
    new = old.copy()
    new.paste("#008200", (1300, 700, 1365, 767))
    fraction, box = diff_box(old, new)
    assert 0 < fraction < 0.1
    assert box[2:] == old.size


def test_small_channel_noise_is_still_ignored():
    gray = Image.new("RGB", (640, 360), (100, 100, 100))
    noise = Image.new("RGB", gray.size, (115, 92, 103))
    assert diff_box(gray, noise) == (0, None)
