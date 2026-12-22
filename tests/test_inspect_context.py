"""Keep the planner's zooms and accessibility hints tied to the same region."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from freefall.providers.fake import FakeProvider
from freefall.types import DisplayGeometry, Frame

from test_guide import guide_brain
from brain_host import as_brain_host


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    # The gates here (guide_brain) name macOS: the brain reads key names like a Mac
    # on every runner (tests/conftest.py).
    as_brain_host(monkeypatch, "macos")


def test_repeated_inspect_shares_one_zoom_in_a_request_only():
    a, b = "inspect 4 5 10 8", "inspect 40 20 30 22"
    brain, recorder = guide_brain([f"{a}\n{b}\n{a}\n", f"{a}\n", 'say "OK"\n'])
    asyncio.run(brain.run("Explain the fields"))

    assert recorder.seen[:4] == [a, b, a, a]
    assert [call["images"] for call in brain.provider.calls] == [1, 3, 2]
    context = brain.provider.calls[1]["messages"][1].content
    assert "Image 2 shows inspect (40, 20, 70, 42)" in context
    assert "Image 3 shows inspect (4, 5, 14, 13)" in context
    assert "Image 4 shows" not in context


def test_equal_pixels_at_different_positions_keep_both_labels():
    # The fixture is a solid color, so these equal-sized zooms have identical JPEGs.
    brain, _ = guide_brain(["inspect 4 5 10 8\ninspect 34 5 10 8\n", 'say "OK"\n'])
    asyncio.run(brain.run("Explain the two positions"))

    call = brain.provider.calls[1]
    assert call["images"] == 3
    assert "Image 2 shows inspect (4, 5, 14, 13)" in call["messages"][1].content
    assert "Image 3 shows inspect (34, 5, 44, 13)" in call["messages"][1].content


def test_retry_keeps_the_same_single_zoom_without_repeating_ax():
    from freefall.providers.base import ProviderError

    a = "inspect 4 5 10 8"
    brain, _ = guide_brain([f"{a}\n{a}\n", 'say "OK"\n'])
    brain.ring.newest().display = DisplayGeometry(1, 0, 0, 128, 96)
    seen, attempts = [], []
    brain.ax_chain = lambda x, y: seen.append((x, y)) or []
    original = brain.provider.stream

    async def serve(messages, *, images, **kwargs):
        attempts.append([(image.label, image.jpeg) for image in images])
        if len(attempts) == 2:
            raise ProviderError("HTTP 503 from fixture", status=503)
        async for item in original(messages, images=images, **kwargs):
            yield item

    brain.provider.stream = serve
    brain._blip_sleep = lambda _: asyncio.sleep(0)
    assert asyncio.run(brain.run("Explain this field")).status == "done"
    assert [len(items) for items in attempts] == [1, 2, 2]
    assert attempts[1] == attempts[2]
    assert len(seen) == 2


@pytest.mark.parametrize("screens", [1, 2, 3])
def test_inspect_numbers_crops_after_the_actual_screen_frames(screens):
    brain, _ = guide_brain(["inspect 96 64 80 70\ninspect 4 5 10 8\n", 'say "OK"\n'])
    brain.cfg.frames_per_turn = 3
    frame = brain.ring.newest()
    for i in range(1, screens):
        brain.ring.push(Frame(frame.jpeg, frame.width, frame.height, 0.1 + i))
    asyncio.run(brain.run("Explain the fields"))

    call = brain.provider.calls[1]
    context = call["messages"][1].content
    assert call["images"] == screens + 2
    assert f"image {screens} for screen coordinates" in context
    assert f"Image {screens + 1} shows inspect (96, 64, 128, 96)" in context
    assert f"Image {screens + 2} shows inspect (4, 5, 14, 13)" in context


@pytest.mark.parametrize(
    ("region", "center"),
    [
        ("96 64 80 70", (112, 80)),  # clipped right and bottom
        ("-8 -4 20 14", (6, 5)),  # clipped left and top
        ("4 5 1 1", (4.5, 5.5)),  # one pixel
    ],
)
def test_inspect_queries_the_center_of_the_visible_pixels(region, center):
    brain, _ = guide_brain([f"inspect {region}\n", 'say "OK"\n'])
    brain.ring.newest().display = DisplayGeometry(1, -300, -50, 256, 192)
    seen = []
    brain.ax_chain = lambda x, y: seen.append((x, y)) or []
    asyncio.run(brain.run("Explain the field"))
    assert seen == [(-300 + 2 * center[0], -50 + 2 * center[1])]
    assert brain.provider.calls[1]["images"] == 2


def test_outside_inspect_does_not_report_an_unrelated_edge_control():
    brain, _ = guide_brain(["inspect 180 120 20 10\n", 'say "OK"\n'])
    brain.ring.newest().display = DisplayGeometry(1, 0, 0, 128, 96)
    seen = []
    brain.ax_chain = lambda x, y: seen.append((x, y)) or []
    asyncio.run(brain.run("Explain the field"))
    assert not seen
    call = brain.provider.calls[1]
    assert call["images"] == 1
    assert "outside the screenshot" in call["messages"][1].content


class _ZoomRecorder(FakeProvider):
    """A provider that keeps the frames the brain sent, so a test can inspect zooms."""

    def __init__(self, script):
        super().__init__(script=script)
        self.sent: list[list[Frame]] = []

    async def stream(self, messages, *, images=(), **kwargs):
        self.sent.append(list(images))
        async for chunk in super().stream(messages, images=images, **kwargs):
            yield chunk


def _screen(width: int, height: int) -> Frame:
    buf = BytesIO()
    Image.new("RGB", (width, height), "white").save(buf, "JPEG")
    return Frame(buf.getvalue(), width, height, 0.1)


def _zoom_of(region: str, screen: tuple[int, int] = (1280, 831)) -> tuple[int, int]:
    script = [f"inspect {region}\n", 'say "OK"\n']
    brain, _ = guide_brain(script)
    brain.provider = _ZoomRecorder(script)
    brain.ring.push(_screen(*screen), seq=18)
    asyncio.run(brain.run("Explain the fields"))
    assert len(brain.provider.sent) == 2
    assert len(brain.provider.sent[1]) == 2
    zoom = brain.provider.sent[1][-1]
    return zoom.width, zoom.height


@pytest.mark.parametrize(
    ("region", "expected"),
    [
        # Thin ribbon/toolbar strip (400x40): short edge magnifies past old 640/long limit,
        # capped at frame width (1280/400 = 3.2 -> 1280x128).
        ("0 0 400 40", (1280, 128)),
        # Narrow strip (200x51): magnified 3.2x to 640x163.
        ("0 0 200 51", (640, 163)),
        # Full-width taskbar/Dock (1280x51): capped at frame width, never shrunk.
        ("0 0 1280 51", (1280, 51)),
        # Medium square dialog crop (300x300): magnified to 640x640, never shrunk.
        ("0 0 300 300", (640, 640)),
        # Already large crop (800x600): kept at original resolution, never shrunk.
        ("0 0 800 600", (800, 600)),
    ],
)
def test_inspect_zoom_magnifies_thin_strips_without_shrinking_large_crops(region, expected):
    assert _zoom_of(region) == expected


def test_a_repeated_inspect_of_an_unchanged_region_is_called_out_then_sent_no_picture():
    from freefall.brain.loop import INSPECT_REPEATED

    told = INSPECT_REPEATED.format(box=(4, 5, 14, 13))
    brain, _ = guide_brain(["inspect 4 5 10 8\n"] * 4 + ["inspect 20 20 10 8\n", 'say "OK"\n'])
    brain.cfg.max_turns = 8
    asyncio.run(brain.run("Click the link"))
    calls = brain.provider.calls
    assert calls[1]["images"] == 2 and told not in calls[1]["messages"][1].content
    assert calls[2]["images"] == 2 and told in calls[2]["messages"][1].content
    assert calls[3]["images"] == 1 and told in calls[3]["messages"][1].content
    assert calls[4]["images"] == 1 and told in calls[4]["messages"][1].content
    assert calls[5]["images"] == 2 and "same picture" not in calls[5]["messages"][1].content


def test_an_inspect_of_a_region_that_changed_is_not_a_repeat():
    brain, _ = guide_brain(['say "OK"\n'])
    box = (4, 5, 44, 35)
    dark, light = Image.new("RGB", (40, 30), (20, 20, 20)), Image.new("RGB", (40, 30), (250, 250, 250))
    assert not brain._same_inspect(box, dark)
    assert brain._same_inspect(box, dark)
    assert not brain._same_inspect(box, light)
    assert not brain._same_inspect((0, 0, 40, 30), light)


def test_the_same_pixels_on_another_display_are_a_new_zoom():
    brain, _ = guide_brain(['say "OK"\n'])
    box, crop = (4, 5, 44, 35), Image.new("RGB", (40, 30), (20, 20, 20))

    def on(display_id, width=128):
        return Frame(b"", width, 96, 0.1, display=DisplayGeometry(display_id, 0, 0, 128, 96))

    assert not brain._same_inspect(box, crop, on(11))
    assert brain._same_inspect(box, crop, on(11))
    assert not brain._same_inspect(box, crop, on(22))
    assert brain._same_inspect(box, crop, on(22))
    assert not brain._same_inspect(box, crop, on(22, width=256))
