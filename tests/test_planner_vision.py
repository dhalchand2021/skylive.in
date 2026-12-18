"""Planner vision-token reduction: downscaled screenshots with coordinates
scaled back to the captured frame, and stable element centres."""

from __future__ import annotations

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.commands import Command, parse_line, scale_from_view
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementTable
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame

from brain_host import as_brain_host

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def cmd(line, **kw):
    p = parse_line(line, **kw)
    assert isinstance(p, Command), p
    return p


def jpeg(width: int, height: int, color: str = "white") -> bytes:
    buf = BytesIO()
    Image.new("RGB", (width, height), color).save(buf, "JPEG")
    return buf.getvalue()


class CapturingProvider(FakeProvider):
    supports_planner_downscale = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen: list[dict] = []

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.seen.append({"messages": list(messages), "images": list(images)})
        async for piece in super().stream(messages, images=images, tools=tools, max_tokens=max_tokens):
            yield piece


def make_brain(script, frame: Frame, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(frame)
    backend = DryRunBackend()
    ks = KillSwitch()
    provider = CapturingProvider(script=script, chunk=500)
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    defaults = {"max_turns": 2, "verify_done": False}
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider, platform="macos"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(**{**defaults, **cfg}),
        printer=lambda msg: None,
    )
    return brain, provider, backend


# ---------------------------------------------------------------- scaling
def test_scale_from_view_maps_every_coordinate_command():
    sx, sy = 1280 / 100, 800 / 50  # x12.8, x16
    out = scale_from_view(cmd("click 60 40", width=100, height=50), 100, 50, 1280, 800)
    assert out.args["x"] == round(60 * sx) and out.args["y"] == round(40 * sy)
    assert out.raw == f"click {out.args['x']} {out.args['y']} left"

    drag = scale_from_view(cmd("drag 10 10 20 20", width=100, height=50), 100, 50, 1280, 800)
    assert (drag.args["x1"], drag.args["y1"], drag.args["x2"], drag.args["y2"]) == (
        round(10 * sx),
        round(10 * sy),
        round(20 * sx),
        round(20 * sy),
    )

    scroll = scale_from_view(cmd("scroll 50 25 3 4", width=100, height=50), 100, 50, 1280, 800)
    assert (scroll.args["x"], scroll.args["y"], scroll.args["dx"], scroll.args["dy"]) == (640, 400, 3, 4)

    inspect = scale_from_view(cmd("inspect 10 10 20 10", width=100, height=50), 100, 50, 1280, 800)
    assert (inspect.args["x"], inspect.args["y"], inspect.args["w"], inspect.args["h"]) == (128, 160, 256, 160)

    circle = scale_from_view(cmd("circle 10 10 5", width=100, height=50), 100, 50, 1280, 800)
    assert circle.args["r"] == round(5 * (sx + sy) / 2)


def test_scale_from_view_handles_draw_lines_and_keeps_text():
    box = scale_from_view(cmd('box 10 10 20 10 "label"', width=100, height=50), 100, 50, 1280, 800)
    assert (box.args["x"], box.args["y"], box.args["w"], box.args["h"]) == (128, 160, 256, 160)
    assert box.args["label"] == "label" and box.raw == 'box 128 160 256 160 "label"'

    pen = scale_from_view(cmd("pen 10 10 5 0 0 5", width=100, height=50), 100, 50, 1280, 800)
    assert (pen.args["x"], pen.args["y"]) == (128, 160)
    assert pen.args["moves"] == [[round(15 * 12.8) - 128, 0], [0, round(15 * 16) - 160]]

    stroke = scale_from_view(cmd("stroke 10 10 20 10 20 20", width=100, height=50), 100, 50, 1280, 800)
    assert stroke.args["pts"] == [[128, 160], [256, 160], [256, 320]]


def test_scale_from_view_leaves_element_and_text_commands_alone():
    for line in ("press return", 'type "hi"', "wait 50", 'say "ok"'):
        original = cmd(line, width=100, height=50)
        assert scale_from_view(original, 100, 50, 1280, 800) is original


def test_element_centres_follow_the_screenshot_view():
    table = ElementTable(
        table="t1",
        frame_seq=1,
        width=1280,
        height=800,
        elements={1: {"role": "AXButton", "title": "Search", "x": 600, "y": 300, "w": 40, "h": 40}},
    )
    assert table.lines("pixels") == ['#1 button "Search" @620,320']
    assert table.lines("pixels", scale=(1024 / 1280, 640 / 800)) == ['#1 button "Search" @496,256']
    # The 0-1000 grid is invariant under image scaling.
    assert table.lines("norm1000", scale=(0.5, 0.5)) == ['#1 button "Search" @484,400']


# ---------------------------------------------------------------- the turn
def test_planner_gets_a_downscaled_frame_and_commands_map_back():
    frame = Frame(jpeg(1280, 800), 1280, 800, 0.0, display=DISPLAY)
    brain, provider, _ = make_brain('click 512 320\ndone "ok"\n', frame)
    result = asyncio.run(brain.run("test"))
    sent = provider.seen[0]["images"]
    assert [(f.width, f.height) for f in sent] == [(1024, 640)]
    with Image.open(BytesIO(sent[0].jpeg)) as im:
        assert im.size == (1024, 640)
    context = provider.seen[0]["messages"][1].content
    assert "Screenshot: 1024x640 px" in context
    timings = [t for t in result.timings if t.command.startswith("click")]
    # 512,320 on the 1024 view -> frame pixels (canonical line names the default button)
    assert timings and timings[0].command == "click 640 400 left"
    assert brain.ring.newest() is frame and frame.width == 1280  # the captured frame is unchanged


def test_planner_max_edge_zero_sends_the_captured_frame():
    frame = Frame(jpeg(1280, 800), 1280, 800, 0.0, display=DISPLAY)
    brain, provider, _ = make_brain('click 640 400\ndone "ok"\n', frame, planner_max_edge=0)
    result = asyncio.run(brain.run("test"))
    assert provider.seen[0]["images"] == [frame]
    assert "Screenshot: 1280x800 px" in provider.seen[0]["messages"][1].content
    assert [t.command for t in result.timings if t.command.startswith("click")] == ["click 640 400"]


def test_grid_space_needs_no_rescale_with_a_smaller_frame():
    class GridProvider(CapturingProvider):
        coordinate_space = "norm1000"

    clock = SessionClock()
    ring = FrameRing()
    frame = Frame(jpeg(1280, 800), 1280, 800, 0.0, display=DISPLAY)
    ring.push(frame)
    backend, ks = DryRunBackend(), KillSwitch()
    provider = GridProvider(script='click 500 500\ndone "ok"\n', chunk=500)
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider, platform="macos"),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=2, verify_done=False),
        printer=lambda msg: None,
    )
    result = asyncio.run(brain.run("test"))
    assert provider.seen[0]["images"][0].width == 1024
    assert [t.command for t in result.timings if t.command.startswith("click")] == ["click 640 400 left"]


def test_an_undecodable_frame_passes_through_unchanged():
    frame = Frame(b"\xff\xd8not-a-real-jpeg", 1280, 800, 0.0, display=DISPLAY)
    brain, provider, _ = make_brain('done "ok"\n', frame)
    asyncio.run(brain.run("test"))
    assert provider.seen[0]["images"] == [frame]
