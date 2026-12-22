"""Keep the planner's zooms and accessibility hints tied to the same region."""

import asyncio

import pytest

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


def test_the_final_request_can_exceed_the_evidence_limit_via_crops():
    """`evidence_images` bounds full frames only: inspect crops are appended
    after selection, so the request can pass the limit — count and numbering
    pinned at the boundary (#1864 review)."""
    brain, _ = guide_brain(
        ["inspect 8 8 20 12\ninspect 4 5 10 8\ninspect 2 2 6 6\n", 'say "OK"\n']
    )
    brain.cfg.frames_per_turn = 3
    brain.cfg.evidence_images = 3
    frame = brain.ring.newest()
    for i in range(2):  # three ring frames: current + 2 recents fill the limit
        brain.ring.push(Frame(frame.jpeg, frame.width, frame.height, 0.1 + i))
    asyncio.run(brain.run("Explain the fields"))

    call = brain.provider.calls[1]
    context = call["messages"][1].content
    assert call["images"] == 6  # 3 selected full frames + 3 appended crops
    assert "image 3 for screen coordinates" in context
    assert "Image 4 shows inspect" in context and "Image 6 shows inspect" in context


def test_a_crop_from_the_previous_display_keeps_its_slot_after_a_display_switch():
    """Provenance at the boundary: the second turn's current screen (display
    B) leads, and the older inspect crop made on display A follows with its
    own label — never merged into the new screen (#1864 review)."""
    brain, _ = guide_brain(["inspect 8 8 20 12\n", 'say "OK"\n'])
    brain.ring.newest().display = DisplayGeometry(11, 0, 0, 256, 192)  # the crop's display
    sent = []
    stream = brain.provider.stream

    def watched(messages, **kw):
        sent.append(list(kw.get("images", ())))
        if len(sent) == 1:
            # The client reports a different display for the second turn.
            f = brain.ring.newest()
            brain.ring.push(
                Frame(f.jpeg, f.width, f.height, 0.2, seq=18, display=DisplayGeometry(22, 300, 0, 640, 480))
            )
        return stream(messages, **kw)

    brain.provider.stream = watched
    asyncio.run(brain.run("Explain the field"))

    second = sent[1]
    assert len(second) == 2
    assert second[0].display.display_id == 22  # the current screen leads
    assert second[1].display is None and second[1].label == "inspect (8, 8, 28, 20)"
