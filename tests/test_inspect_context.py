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
    """A provider that keeps the frames the brain sent, so a test can look
    at the zoom itself."""

    def __init__(self, script):
        super().__init__(script=script)
        self.sent: list[list[Frame]] = []

    async def stream(self, messages, *, images=(), **kwargs):
        self.sent.append(list(images))
        async for chunk in super().stream(messages, images=images, **kwargs):
            yield chunk


def _screen(width: int, height: int) -> Frame:
    """A screenshot big enough for the crops these tests ask for."""
    buf = BytesIO()
    Image.new("RGB", (width, height), "white").save(buf, "JPEG")
    return Frame(buf.getvalue(), width, height, 0.1)


@pytest.mark.parametrize(
    ("region", "expected"),
    [
        # A region wider than 640 px used to keep its own size: the zoom was
        # only scaled up, so the model saw the same pixels as the screen.
        ("850 100 850 41", (640, 30)),
        # A region whose long edge is exactly 640 px stays as it is.
        ("640 100 640 81", (640, 81)),
        # A small region is magnified to a 640 px long edge.
        ("160 100 160 51", (640, 204)),
        # A very small region stops at the 4x cap instead of being blown up.
        ("100 100 100 51", (400, 204)),
    ],
)
def test_inspect_zoom_is_scaled_to_a_640_pixel_long_edge(region, expected):
    script = [f"inspect {region}\n", 'say "OK"\n']
    brain, _ = guide_brain(script)
    brain.provider = _ZoomRecorder(script)
    brain.ring.push(_screen(2048, 256), seq=18)
    asyncio.run(brain.run("Explain the fields"))
    # Turn 1 sent the screen; turn 2 sent the screen and the zoom.
    assert len(brain.provider.sent) == 2
    assert len(brain.provider.sent[1]) == 2
    zoom = brain.provider.sent[1][-1]
    assert (zoom.width, zoom.height) == expected
