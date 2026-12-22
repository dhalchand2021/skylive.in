"""Local tracker, client metadata and outgoing images. No device or API needed."""

import asyncio
import json
from io import BytesIO
from types import SimpleNamespace as Obj
from unittest.mock import patch

import pytest
from PIL import Image, ImageDraw

from freefall.act.ax import AXElement
from freefall.brain.gaze import GAZE_HINT, GazeCircle, mark_gaze
from freefall.capture.gate import encode_jpeg
from freefall.capture.gaze import beam_point, tracker, udp_point
from freefall.cli import build_parser
from freefall.config import Config
from freefall.live.agent import LiveAgent
from freefall.live.fake import FakeLiveBackend
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER, Session
from freefall.types import DisplayGeometry, Frame


def test_beam_uses_screen_of_attention_and_drops_unreliable_or_offscreen_samples():
    bounds = Obj(top_left=Obj(x=605, y=-1080), bottom_right=Obj(x=2524, y=-1))
    gaze = Obj(screen_geometry=bounds, confidence=2, point_of_regard=Obj(x=800, y=-1))
    user = Obj(timestamp_in_seconds=Obj(value=1.0), screen_of_attention_gaze=gaze)
    assert beam_point(user) == (800, -1)
    gaze.point_of_regard.y = 0
    assert beam_point(user) is None
    gaze.point_of_regard.y = -100
    for confidence in [0, 1]:
        gaze.confidence = confidence
        assert beam_point(user) is None
    gaze.confidence = 3
    user.timestamp_in_seconds.value = -1
    assert beam_point(user) is None


def test_local_datagrams_expire_and_reject_invalid_values():
    assert udp_point(b"[10,-20,5.5]", 10.1) == (-20, 5.5)
    for packet in [
        b"[]",
        b"[9,1,1]",
        b"[11,1,1]",
        b"[10,true,5]",
        b"[10,1,NaN]",
        b"[10,1e309,2]",
        b"[10,1]",
        b"{}",
        b"\xff",
    ]:
        assert udp_point(packet, 10.1) is None


@pytest.mark.parametrize("source", ["fovea", "udp"])
def test_local_tracker_follows_the_latest_point_and_clears_on_loss(source):
    args = build_parser().parse_args(["run", "--gaze", source, "--text", "Describe this"])
    with patch("freefall.capture.gaze.socket.socket") as socket, patch("freefall.capture.gaze.time") as clock:
        sock = socket.return_value.__enter__.return_value
        clock.time.return_value = 10.25
        with tracker(args.gaze) as read:
            sock.bind.assert_called_once_with(("127.0.0.1", 8766))
            sock.setblocking.assert_called_once_with(False)
            sock.recv.side_effect = [b"[10,40,80]", b"[10.2,-100.5,72]", BlockingIOError]
            assert read() == (-100.5, 72)
            sock.recv.side_effect = [b"[]", BlockingIOError]
            assert read() is None
            sock.recv.side_effect = [b"[10.25,120,60]", BlockingIOError, BlockingIOError]
            assert read() == (120, 60)
            clock.time.return_value = 10.51
            assert read() is None


JPEG = encode_jpeg(Image.new("RGB", (240, 120), "white"))


async def session(enabled=True):
    s = Session(Config(provider="fake:demo", decider="local", frames_per_turn=2))
    await s.create({"capabilities": ["gaze"] if enabled else []})
    for seq in [1, 2]:
        s.media(HEADER.pack(1, 0.1, seq) + JPEG)
    return s


async def hint(s, point, seq=2):
    await s.receive(json.dumps({"type": "media.frame.meta", "data": {"seq": seq, "gaze": point}}))


def assert_ring(frame, x, y, radius=16):
    with Image.open(BytesIO(frame.jpeg)) as img:
        assert img.size == (240, 120)
        assert min(img.getpixel((x, y))) > 235
        r, g, b = img.getpixel((x + radius - 3, y))
        assert r > 200 and g < 80 and b > 150


@pytest.mark.parametrize("radius", [8, 16, 32, 64])
def test_radius_in_screenshot_pixels(radius):
    f = Frame(JPEG, 240, 120, 0)
    image = mark_gaze(f, GazeCircle(120, 60, radius))
    assert_ring(image, 120, 60, radius)
    with Image.open(BytesIO(image.jpeg)) as img:
        assert min(img.getpixel((120 + radius + 3, 60))) > 230
        assert min(img.getpixel((120 + radius - 7, 60))) > 230


@pytest.mark.parametrize("enabled", [False, True])
def test_planner_sees_only_the_current_hint_without_modifying_observations(enabled):
    class Planner(FakeProvider):
        async def stream(self, messages, *, images, **kwargs):
            assert images[0].jpeg == JPEG
            assert (GAZE_HINT in messages[0].content) == enabled
            if enabled:
                assert_ring(images[1], 60, 70)
            else:
                assert images[1].jpeg == JPEG
            self.calls.append(images)
            yield 'done "ok"\n'

    async def run():
        s = await session(enabled)
        await hint(s, [60, 70, 16])
        model = Planner()
        await s.brain(model=model).run("Describe the item here")
        assert len(model.calls) == 1
        frame = s.ring.newest()
        assert frame.jpeg == JPEG and not frame.changed
        assert "gaze" not in frame.meta and "gaze" not in s.state
        await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("mode,request_text", [("dry-run", "open this"), ("guide", "打开这个")])
def test_feed_gaze_takes_priority_over_mouse_hint(mode, request_text):
    # The pointer rests on the first post while the user looks at the fourth.
    feed = Image.new("RGB", (240, 120), "white")
    draw = ImageDraw.Draw(feed)
    for index in range(5):
        y = index * 24
        draw.text((8, y + 5), f"@author{index + 1}   Post {index + 1}", fill="black")
        draw.line((0, y, 239, y), fill="gray")

    class Planner(FakeProvider):
        async def stream(self, messages, *, images, **kwargs):
            self.calls.append((messages, images))
            yield 'say "Which post?"\n'

    async def run():
        s = Session(Config(provider="fake:demo", decider="local"))
        await s.create({"capabilities": ["gaze"], "modes": ["guide"], "mode": mode})
        s.media(HEADER.pack(1, 0.1, 1) + encode_jpeg(feed))
        s.ring.newest().display = DisplayGeometry(1, 0, 0, 240, 120, 1)
        model = Planner()
        for point in ([155, 84, 8], []):
            await hint(s, point, seq=1)
            brain = s.brain(model=model)
            brain.cursor = lambda: (12, 12)
            brain.ax_chain = lambda x, y: [AXElement(role="AXLink", title="First post")]
            await brain.run(request_text)
        ((system, user), images), ((fallback, context), _) = model.calls
        assert system.role == "system" and GAZE_HINT in system.content
        assert ("Guide mode" in system.content) == (mode == "guide")
        assert request_text in user.content and "First post" not in user.content
        assert_ring(images[-1], 155, 84, 8)
        assert GAZE_HINT not in fallback.content
        if request_text == "open this":
            assert "First post" in context.content
        await s.close()

    asyncio.run(run())


def test_only_the_latest_seq_can_change_gaze_and_hints_expire():
    async def run():
        s = await session()
        f = s.ring.newest()
        for invalid in (
            [],
            None,
            [True, 0, 16],
            [1.2, 3, 16],
            [0, -1, 16],
            [240, 0, 16],
            [0, 120, 16],
            [0],
            [1, 2],
            [1, 2, 7],
            [1, 2, 65],
            [1, 2, 16.5],
        ):
            await hint(s, [10, 20, 16])
            assert s.gaze(f) == (10, 20, 16)
            await hint(s, invalid)
            assert s.gaze(f) is None
        await hint(s, [60, 60, 16])
        await hint(s, [15, 20, 16], seq=1)
        assert s.gaze(f) == (60, 60, 16)
        assert s.gaze(s.ring.latest(2)[0]) is None
        s.gaze.updated -= 1
        assert s.gaze(f) is None
        await hint(s, [60, 60, 16])
        s.media(HEADER.pack(1, 0.3, 3) + JPEG)
        assert s.gaze(s.ring.newest()) is None
        await s.close()

    asyncio.run(run())


def test_gaze_waits_for_a_new_frame_after_a_privacy_hold():
    async def run():
        s = await session()
        f = s.ring.newest()
        await hint(s, [40, 50, 16])
        assert s.gaze(f) == (40, 50, 16)
        s.note_frames_held("password field")
        await hint(s, [80, 60, 16])
        assert s.gaze(f) is None
        s.note_frames_held(None)
        await hint(s, [120, 60, 16])
        assert s.gaze(f) is None
        s.media(HEADER.pack(1, 0.3, 3) + JPEG)
        await hint(s, [160, 60, 16], seq=3)
        assert s.gaze(s.ring.newest()) == (160, 60, 16)
        await s.close()

    asyncio.run(run())


def test_live_gaze_moves_and_clears_on_static_screen_even_with_crop_backend():
    class Backend(FakeLiveBackend):
        prefers_crops = True

        async def send_frame(self, frame, note=""):
            assert not note
            await frames.put(frame)
            return True

    async def run():
        s = await session()
        await hint(s, [40, 50, 16])
        backend = Backend()
        agent = LiveAgent(s, backend, None, None, gaze=s.gaze)
        agent.frame_gap = lambda: 0
        await agent.start()
        try:
            async with asyncio.timeout(2):
                assert GAZE_HINT in backend.system
                assert "find, act, or task" in backend.system
                assert_ring(await frames.get(), 40, 50)
                await hint(s, [45, 51, 16])  # small jitter
                await asyncio.sleep(0.04)
                assert frames.empty()
                await hint(s, [160, 60, 16])
                assert_ring(await frames.get(), 160, 60)
                await hint(s, [160, 60, 32])
                assert_ring(await frames.get(), 160, 60, 32)
                await hint(s, [])
                assert (await frames.get()).jpeg == JPEG
            assert s.ring.seq == 2 and agent.metrics.crops_sent == 0
        finally:
            await agent.close()
            await s.close()

    frames = asyncio.Queue()
    asyncio.run(run())
