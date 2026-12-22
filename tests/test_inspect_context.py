"""Keep the planner's zooms and accessibility hints tied to the same region."""

import asyncio

import pytest

from freefall.commands import NORM1000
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


def test_the_zoom_feedback_names_the_region_and_the_conversion():
    """The planner must be able to turn a point in a zoom into a screen point."""
    brain, _ = guide_brain(["inspect 96 64 80 70\n", 'say "OK"\n'])
    asyncio.run(brain.run("Explain the fields"))
    context = brain.provider.calls[1]["messages"][1].content
    assert "Image 2 shows inspect (96, 64, 128, 96)" in context
    # The region the zoom covers, in screen pixels (clipped to the frame).
    assert "left=96, top=64, right=128, bottom=96" in context
    # The magnification.
    assert "larger than the region it covers" in context
    # The two anchors: a point in the zoom is between the screen pixels the
    # zoom's own corners sit at.
    assert "Its top-left pixel is screen pixel (96, 64)" in context
    assert "bottom-right pixel is screen pixel (127, 95)" in context


def test_every_zoom_gets_its_own_region_and_formula():
    brain, _ = guide_brain(["inspect 96 64 80 70\ninspect 4 5 10 8\n", 'say "OK"\n'])
    asyncio.run(brain.run("Explain the fields"))
    context = brain.provider.calls[1]["messages"][1].content
    assert "left=96, top=64, right=128, bottom=96" in context
    assert "left=4, top=5, right=14, bottom=13" in context
    assert "Its top-left pixel is screen pixel (96, 64)" in context
    assert "Its top-left pixel is screen pixel (4, 5)" in context
    assert "bottom-right pixel is screen pixel (13, 12)" in context


def test_the_zoom_feedback_does_not_write_the_division_formula():
    """The division form measured harmful: the planner divides the *screen*
    coordinate a second time and lands far from the target."""
    brain, _ = guide_brain(["inspect 96 64 80 70\n", 'say "OK"\n'])
    asyncio.run(brain.run("Explain the fields"))
    context = brain.provider.calls[1]["messages"][1].content
    assert "zx/" not in context
    assert "zy/" not in context


def test_the_zoom_feedback_does_not_use_the_old_pixel_bounds_wording():
    """The old wording only named the bounds; it never said how to convert.
    This test fails if the old sentence comes back."""
    brain, _ = guide_brain(["inspect 96 64 80 70\n", 'say "OK"\n'])
    asyncio.run(brain.run("Explain the fields"))
    context = brain.provider.calls[1]["messages"][1].content
    assert "Zooms from the previous turn use pixel bounds" not in context


def test_the_zoom_feedback_says_which_image_is_the_screen():
    brain, _ = guide_brain(["inspect 96 64 80 70\n", 'say "OK"\n'])
    brain.cfg.frames_per_turn = 2
    frame = brain.ring.newest()
    brain.ring.push(Frame(frame.jpeg, frame.width, frame.height, 0.2))
    asyncio.run(brain.run("Explain the fields"))
    context = brain.provider.calls[1]["messages"][1].content
    assert "Use image 2 for screen coordinates." in context
    # The zoom is the image after the two screen frames.
    assert "Image 3 shows inspect (96, 64, 128, 96)" in context
    assert "Its top-left pixel is screen pixel (96, 64)" in context


def test_the_zoom_feedback_on_the_grid_says_how_to_convert_to_the_grid():
    """A planner on the 0-1000 grid needs the grid mapping as well, or it
    reads the pixel numbers as grid numbers."""
    brain, _ = guide_brain(["inspect 96 64 80 70\n", 'say "OK"\n'])
    brain.cfg.coordinate_space = NORM1000
    brain.space = NORM1000  # the space is read once, when the brain is built
    asyncio.run(brain.run("Explain the fields"))
    context = brain.provider.calls[1]["messages"][1].content
    assert "On the 0-1000 grid you write" in context
    # On the grid the inspect region is read as grid numbers, so it lands at
    # (12, 6, 22, 13) in the frame's pixels.
    assert "(12*1000/128, 6*1000/96)" in context
    assert "to (164, 125)" in context
