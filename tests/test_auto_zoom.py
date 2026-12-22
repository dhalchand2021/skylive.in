import asyncio

import pytest

from freefall.brain.auto_zoom import automatic_inspect
from freefall.types import Frame
from test_guide import guide_brain
from brain_host import as_brain_host

REQUEST = (
    "Describe all seven monitors and what you see on them. And then zoom in to the one containing Activity Monitor."
)
ANSWER = "3. **Top-Center**: A browser.\n4. **Bottom-Center**: System Settings and Activity Monitor windows."
RECT = "inspect 781 391 694 390"


def desktop():
    bounds = [
        (-6000, -240, 7080, 2160),
        (0, 0, 1080, 1920),
        (-6000, 0, 1080, 1920),
        (-4920, 0, 1080, 1920),
        (-3840, -240, 1920, 1080),
        (-3840, 840, 1920, 1080),
        (-1920, -240, 1920, 1080),
        (-1920, 840, 1920, 1080),
    ]
    displays = {i: dict(origin=[x, y], width_pt=w, height_pt=h) for i, (x, y, w, h) in enumerate(bounds)}
    return Frame(b"", 2560, 781, 0, meta=dict(display=0, overview=displays, adaptive_zoom=True))


@pytest.mark.parametrize(
    "task,answer",
    [
        (REQUEST, ANSWER),
        ("Zoom in on monitor 4", ""),
        ("Zoom into Activity Monitor", "Activity Monitor is on display 4."),
        ("Take a closer look at the Activity Monitor window", "Monitor 4: Activity Monitor"),
    ],
)
def test_unique_match(task, answer):
    assert automatic_inspect(task, answer, desktop()) == RECT


@pytest.mark.parametrize(
    "task,answer",
    [
        ("Do not zoom into monitor 4", ANSWER),
        ("Describe the monitors", ANSWER),
        ("Zoom out on monitor 4", ANSWER),
        ("Zoom into monitor 8", ANSWER),
        ("Zoom into monitors 3 and 4", ANSWER),
        (REQUEST, ANSWER + "\n7. Activity Monitor"),
        (REQUEST, "I will zoom into Activity Monitor."),
        (REQUEST, "Monitor 4 does not show Activity Monitor"),
    ],
)
def test_no_guess(task, answer):
    assert automatic_inspect(task, answer, desktop()) is None


def test_disabled_or_single_screen():
    frame = desktop()
    frame.meta["adaptive_zoom"] = False
    assert automatic_inspect(REQUEST, ANSWER, frame) is None
    frame.meta.update(adaptive_zoom=True, display=1)
    assert automatic_inspect(REQUEST, ANSWER, frame) is None


@pytest.mark.parametrize("explicit", [True, False])
def test_guide_continues_once_after_promised_zoom(explicit, monkeypatch):
    as_brain_host(monkeypatch, "macos")
    first = 'answer "1. Browser\\n2. Activity Monitor. I will zoom in."\nbox 64 0 64 96 "Monitor 2"\n'
    line = "inspect 64 0 64 96"
    brain, recorder = guide_brain([first + (line + "\n" if explicit else ""), 'answer "Monitor 2: Activity Monitor"\n'])
    frame = brain.ring.newest()
    frame.meta.update(
        display=0,
        adaptive_zoom=True,
        overview={
            0: dict(origin=[0, 0], width_pt=1280, height_pt=960),
            1: dict(origin=[0, 0], width_pt=640, height_pt=960),
            2: dict(origin=[640, 0], width_pt=640, height_pt=960),
        },
    )
    result = asyncio.run(brain.run(REQUEST))
    assert result.status == "done"
    assert recorder.seen.count(line) == 1
    assert len(brain.provider.calls) == 2
    assert brain.provider.calls[1]["images"] == 2


def test_full_guide_replay_with_seven_boxes_and_fresh_detail(monkeypatch):
    from io import BytesIO
    from PIL import Image
    from freefall.act.executor import ExecResult

    as_brain_host(monkeypatch, "macos")
    text = ANSWER.replace("\n", "\\n") + "\\nI will now zoom in on the monitor containing Activity Monitor."
    boxes = [
        (0, 87, 391, 694),
        (391, 87, 390, 694),
        (781, 0, 694, 391),
        (781, 391, 694, 390),
        (1475, 0, 694, 391),
        (1475, 391, 694, 390),
        (2169, 87, 391, 694),
    ]
    first = f'answer "{text}"\n' + "".join(
        f'box {x} {y} {w} {h} "Monitor {i}"\n' for i, (x, y, w, h) in enumerate(boxes, 1)
    )
    brain, rec = guide_brain([first, 'answer "Activity Monitor is on monitor 4."\n'])
    frame = desktop()
    data = BytesIO()
    Image.new("RGB", (2560, 781), "white").save(data, "JPEG")
    frame.jpeg = data.getvalue()
    brain.ring.push(frame, seq=18)

    async def capture(cmd, source):
        rec.seen.append(cmd.raw)
        result = ExecResult(cmd, posted_t=0.0)
        if cmd.verb == "inspect":
            buf = BytesIO()
            Image.new("RGB", (1920, 1080), "blue").save(buf, "JPEG")
            result.detail = Frame(buf.getvalue(), 1920, 1080, 0, label="fresh close-up of monitor 4")
        return result

    rec.execute = capture
    result = asyncio.run(brain.run(REQUEST))
    assert result.status == "done"
    assert rec.seen[8] == RECT
    assert len(brain.provider.calls) == 2
    assert "fresh close-up of monitor 4" in brain.provider.calls[1]["messages"][1].content
