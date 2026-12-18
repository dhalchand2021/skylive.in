from __future__ import annotations

import ctypes
import math
import sys
import threading
import tkinter as tk
from dataclasses import dataclass
from typing import Any

import pytest

from freefall.windows_overlay import (
    CaptureExclusionReport,
    CompanionOverlay,
    OVERLAY_EXSTYLE,
    ScreenBounds,
    TRANSPARENT_KEY,
    WDA_EXCLUDEFROMCAPTURE,
    WDA_MONITOR,
    WS_EX_APPWINDOW,
    _enable_capture_exclusion,
    dpi_to_scale,
    map_draw_params,
    map_frame_point,
    normalize_color,
    normalize_status_text,
)


# ---------------------------------------------------------------------------
# Pure mapping and state helpers
# ---------------------------------------------------------------------------


def test_map_frame_point_identity_translation_and_negative_origin():
    assert map_frame_point(100, 50) == (100.0, 50.0)
    assert map_frame_point(100, 50, region=(-1920, 0, 1920, 1080)) == (-1820.0, 50.0)
    assert map_frame_point(
        1280,
        720,
        region=(-1920, -120, 3840, 2160),
        frame_size=(2560, 1440),
    ) == (0.0, 960.0)
    assert map_frame_point(
        320,
        180,
        region={"x": -1920, "y": -120, "width": 1920, "height": 1080},
        frame_size={"width": 1280, "height": 720},
    ) == (-1440.0, 150.0)


def test_map_draw_params_supports_every_protocol_shape():
    region = (-1920, -120, 1920, 1080)
    frame = (1280, 720)  # 1.5x in both axes

    assert map_draw_params("circle", {"x": 100, "y": 50, "r": 20}, region, frame) == {
        "x": -1770.0,
        "y": -45.0,
        "r": 30.0,
    }
    assert map_draw_params("circle", {"x": 100, "y": 50, "w": 40, "h": 20}, region, frame) == {
        "x": -1770.0,
        "y": -45.0,
        "w": 60.0,
        "h": 30.0,
    }
    assert map_draw_params(
        "highlight", {"x": 10, "y": 20, "w": 100, "h": 50}, region, frame
    ) == {"x": -1905.0, "y": -90.0, "w": 150.0, "h": 75.0}
    assert map_draw_params("rect", {"x": 10, "y": 20, "w": 100, "h": 50}, region, frame) == {
        "x": -1905.0,
        "y": -90.0,
        "w": 150.0,
        "h": 75.0,
    }
    assert map_draw_params(
        "arrow", {"x1": 10, "y1": 20, "x2": 100, "y2": 80}, region, frame
    ) == {"x1": -1905.0, "y1": -90.0, "x2": -1770.0, "y2": 0.0}
    assert map_draw_params(
        "line", {"x1": 10, "y1": 20, "x2": 100, "y2": 80}, region, frame
    ) == {"x1": -1905.0, "y1": -90.0, "x2": -1770.0, "y2": 0.0}
    assert map_draw_params(
        "text",
        {"x": 10, "y": 20, "w": 100, "h": 40, "text": "hello"},
        region,
        frame,
    ) == {"x": -1905.0, "y": -90.0, "w": 150.0, "h": 60.0, "text": "hello"}
    assert map_draw_params(
        "label",
        {"x": 10, "y": 20, "w": 100, "h": 40, "label": "点击这里"},
        region,
        frame,
    ) == {"x": -1905.0, "y": -90.0, "w": 150.0, "h": 60.0, "text": "点击这里"}
    assert map_draw_params("clear", {}, region, frame) == {}
    assert map_draw_params("rectangle", {"x": 1, "y": 2, "w": 3, "h": 4})["w"] == 3.0
    assert map_draw_params("ellipse", {"x": 1, "y": 2, "w": 3, "h": 4})["h"] == 4.0


def test_map_draw_params_region_only_and_frame_only():
    translated = map_draw_params(
        "highlight", {"x": 10, "y": 20, "w": 30, "h": 40}, region=(-1920, 100, 1920, 1080)
    )
    assert translated == {"x": -1910.0, "y": 120.0, "w": 30.0, "h": 40.0}
    unscaled = map_draw_params(
        "highlight", {"x": 10, "y": 20, "w": 30, "h": 40}, frame_size=(1280, 720)
    )
    assert unscaled == {"x": 10.0, "y": 20.0, "w": 30.0, "h": 40.0}


def test_radial_circle_keeps_circular_shape_under_nonuniform_mapping():
    mapped = map_draw_params(
        "circle",
        {"x": 50, "y": 20, "r": 10},
        region=(100, 200, 400, 300),
        frame_size=(200, 200),
    )
    assert mapped["x"] == 200.0
    assert mapped["y"] == 230.0
    assert mapped["r"] == pytest.approx(10.0 * math.sqrt(3.0))


@pytest.mark.parametrize(
    ("shape", "params", "region", "frame"),
    [
        ("circle", {"x": 0, "y": 0}, None, None),
        ("circle", {"x": 0, "y": 0, "r": 0}, None, None),
        ("circle", {"x": 0, "y": 0, "w": 10, "h": 0}, None, None),
        ("rect", {"x": 0, "y": 0, "w": 0, "h": 10}, None, None),
        ("highlight", {"x": 0, "y": 0, "w": 10}, None, None),
        ("arrow", {"x1": 0, "y1": 0, "x2": 1}, None, None),
        ("line", {"x1": True, "y1": 0, "x2": 1, "y2": 1}, None, None),
        ("text", {"x": float("nan"), "y": 0}, None, None),
        ("unknown", {}, None, None),
        ("circle", {"x": 0, "y": 0, "r": 10}, (0, 0, 0, 100), (100, 100)),
        ("circle", {"x": 0, "y": 0, "r": 10}, (0, 0, 100, 100), (0, 100)),
        ("circle", {"x": 0, "y": 0, "r": 10}, (0, 0, 100), (100, 100)),
        ("circle", {"x": 0, "y": 0, "r": 10}, "not-a-region", None),
    ],
)
def test_mapping_rejects_invalid_geometry(shape, params, region, frame):
    with pytest.raises(ValueError):
        map_draw_params(shape, params, region=region, frame_size=frame)


def test_status_aliases_colors_and_dpi_helpers():
    assert normalize_status_text("Listening") == ("listening", "Listening")
    assert normalize_status_text("waiting_for_you") == ("paused", "Waiting for you")
    assert normalize_status_text("Waiting for you") == ("paused", "Waiting for you")
    assert normalize_status_text("completed") == ("done", "Done")
    assert normalize_status_text("failed") == ("error", "Error")
    assert normalize_status_text("Connecting") == ("idle", "Connecting")
    assert normalize_status_text("") == ("idle", "Idle")

    assert normalize_color("#ABC") == "#aabbcc"
    assert normalize_color("#4285ff") == "#4285ff"
    assert normalize_color("#11223380") == "#112233"
    assert normalize_color("red") == "#4285ff"
    assert normalize_color(None, "#000000") == "#000000"
    assert normalize_color(TRANSPARENT_KEY) == "#4285ff"

    assert dpi_to_scale(96) == 1.0
    assert dpi_to_scale(120) == 1.25
    assert dpi_to_scale(144) == 1.5
    assert dpi_to_scale(32) == 1.0
    assert dpi_to_scale(1000) == 4.0
    with pytest.raises(ValueError):
        dpi_to_scale(0)
    with pytest.raises(ValueError):
        dpi_to_scale(float("inf"))


# ---------------------------------------------------------------------------
# Capture exclusion status
# ---------------------------------------------------------------------------


class _FakeAffinityApi:
    def __init__(self, results: list[tuple[bool, int]]) -> None:
        self.results = list(results)
        self.calls: list[tuple[int, int]] = []

    def set_affinity(self, hwnd: int, value: int) -> tuple[bool, int]:
        self.calls.append((hwnd, value))
        return self.results.pop(0)


def test_capture_exclusion_primary_success():
    api = _FakeAffinityApi([(True, 0)])
    report = _enable_capture_exclusion(0x1234, api=api, platform="win32")
    assert report.status == "active"
    assert report.supported and report.protected
    assert report.affinity == "WDA_EXCLUDEFROMCAPTURE"
    assert report.error is None
    assert api.calls == [(0x1234, WDA_EXCLUDEFROMCAPTURE)]
    assert report["status"] == "active"
    assert report.get("protected") is True


def test_capture_exclusion_reports_monitor_fallback():
    api = _FakeAffinityApi([(False, 87), (True, 0)])
    report = _enable_capture_exclusion(42, api=api, platform="win32")
    assert report.status == "fallback"
    assert report.protected and not report.supported
    assert report.affinity == "WDA_MONITOR"
    assert "87" in (report.error or "")
    assert report.winerror == 87
    assert api.calls == [(42, WDA_EXCLUDEFROMCAPTURE), (42, WDA_MONITOR)]


def test_capture_exclusion_reports_unsupported_without_swallowing_errors():
    api = _FakeAffinityApi([(False, 87), (False, 5)])
    report = _enable_capture_exclusion(7, api=api, platform="win32")
    assert report.status == "unsupported"
    assert not report.protected and not report.supported
    assert report.affinity is None
    assert "87" in (report.error or "") and "5" in (report.error or "")
    assert report.winerror == 5


def test_capture_exclusion_non_windows_and_missing_handle():
    api = _FakeAffinityApi([])
    non_windows = _enable_capture_exclusion(1, api=api, platform="linux")
    assert non_windows.status == "unsupported_platform"
    assert non_windows.error and api.calls == []
    missing = _enable_capture_exclusion(None, api=api, platform="win32")
    assert missing.status == "no_window"
    assert missing.error and api.calls == []


# ---------------------------------------------------------------------------
# Mock-root Tk harness
# ---------------------------------------------------------------------------


@dataclass
class _Timer:
    ident: int
    due: float
    callback: Any
    args: tuple[Any, ...]
    cancelled: bool = False


class _FakeRoot:
    def __init__(self) -> None:
        self.now_ms = 0.0
        self.timers: dict[int, _Timer] = {}
        self._next = 1

    @property
    def now(self) -> float:
        return self.now_ms / 1000.0

    def after(self, delay_ms: int, callback: Any, *args: Any) -> int:
        ident = self._next
        self._next += 1
        self.timers[ident] = _Timer(ident, self.now_ms + float(delay_ms), callback, args)
        return ident

    def after_cancel(self, ident: int) -> None:
        timer = self.timers.get(ident)
        if timer is not None:
            timer.cancelled = True

    def active_timers(self) -> list[_Timer]:
        return [t for t in self.timers.values() if not t.cancelled]

    def advance(self, ms: float) -> None:
        target = self.now_ms + float(ms)
        while True:
            due = [
                timer
                for timer in self.timers.values()
                if not timer.cancelled and timer.due <= target
            ]
            if not due:
                break
            timer = min(due, key=lambda item: (item.due, item.ident))
            self.timers.pop(timer.ident, None)
            self.now_ms = timer.due
            timer.callback(*timer.args)
        self.now_ms = target


class _FakeCanvas:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self._next_id = 1
        self.thread_ids: set[int] = set()

    def _create(self, kind: str, coords: tuple[Any, ...], options: dict[str, Any]) -> int:
        self.thread_ids.add(threading.get_ident())
        ident = self._next_id
        self._next_id += 1
        tags = options.get("tags", ())
        if isinstance(tags, str):
            tags = (tags,)
        record = {
            "id": ident,
            "kind": kind,
            "coords": [float(v) for v in coords if isinstance(v, (int, float))],
            "opts": dict(options),
            "tags": tuple(tags),
        }
        self.items.append(record)
        return ident

    def create_polygon(self, *coords: Any, **kwargs: Any) -> int:
        return self._create("polygon", coords, kwargs)

    def create_oval(self, *coords: Any, **kwargs: Any) -> int:
        return self._create("oval", coords, kwargs)

    def create_line(self, *coords: Any, **kwargs: Any) -> int:
        return self._create("line", coords, kwargs)

    def create_arc(self, *coords: Any, **kwargs: Any) -> int:
        return self._create("arc", coords, kwargs)

    def create_text(self, *coords: Any, **kwargs: Any) -> int:
        return self._create("text", coords, kwargs)

    def delete(self, *spec: Any) -> None:
        if not spec or "all" in spec:
            self.items.clear()
            return
        targets = set(spec)
        kept = []
        for item in self.items:
            if item["id"] in targets or any(tag in targets for tag in item["tags"]):
                continue
            kept.append(item)
        self.items = kept

    def bbox(self, item_id: int) -> tuple[int, int, int, int] | None:
        item = self._item(item_id)
        if item is None or item["kind"] != "text":
            return None
        text = str(item["opts"].get("text", ""))
        font = item["opts"].get("font", ("Segoe UI", -13))
        px = abs(int(font[1])) if isinstance(font, tuple) and len(font) > 1 else 13
        char_width = max(3.0, px * 0.58)
        natural = max(1, len(text)) * char_width
        width_limit = item["opts"].get("width")
        x = float(item["coords"][0]) if item["coords"] else 0.0
        y = float(item["coords"][1]) if len(item["coords"]) > 1 else 0.0
        if width_limit:
            limit = float(width_limit)
            lines = max(1, int(math.ceil(natural / max(1.0, limit))))
            width = min(natural, limit)
        else:
            lines = 1
            width = natural
        height = lines * (px + 3.0)
        return int(x), int(y), int(math.ceil(x + width)), int(math.ceil(y + height))

    def _item(self, item_id: int) -> dict[str, Any] | None:
        for item in self.items:
            if item["id"] == item_id:
                return item
        return None

    def with_tag(self, tag: str) -> list[dict[str, Any]]:
        return [item for item in self.items if tag in item["tags"]]


class _FakeOverlayWindow:
    def __init__(
        self,
        root: Any,
        bounds: ScreenBounds,
        capture: CaptureExclusionReport | None = None,
        errors: list[str] | None = None,
    ) -> None:
        self.root = root
        self.bounds = bounds
        self.canvas = _FakeCanvas()
        self.hwnd = 0xCAFE
        self.transparent_ok = True
        self.font_family = "Segoe UI"
        self.capture_exclusion = capture or CaptureExclusionReport(
            "active",
            affinity="WDA_EXCLUDEFROMCAPTURE",
            winerror=0,
        )
        self.errors = list(errors or [])
        self.destroyed = False
        self.alive = True

    def destroy(self) -> None:
        self.destroyed = True
        self.alive = False


def _make_overlay(
    *,
    bounds: ScreenBounds | None = None,
    cursor: tuple[float, float] | None = (0.0, 0.0),
    capture: CaptureExclusionReport | None = None,
    window_errors: list[str] | None = None,
) -> tuple[_FakeRoot, _FakeOverlayWindow, CompanionOverlay]:
    root = _FakeRoot()
    active_bounds = bounds or ScreenBounds(-1920, 0, 3840, 1080)
    holder: dict[str, _FakeOverlayWindow] = {}

    def factory(_root: Any, given_bounds: ScreenBounds) -> _FakeOverlayWindow:
        window = _FakeOverlayWindow(_root, given_bounds, capture, window_errors)
        holder["window"] = window
        return window

    overlay = CompanionOverlay(
        root,
        bounds=active_bounds,
        window_factory=factory,
        clock=lambda: root.now,
        cursor_provider=lambda: cursor,
        scale_provider=lambda _x, _y: 1.0,
    )
    return root, holder["window"], overlay


def _texts(canvas: _FakeCanvas, tag: str | None = None) -> list[str]:
    items = canvas.with_tag(tag) if tag else canvas.items
    return [str(item["opts"].get("text", "")) for item in items if item["kind"] == "text"]


# ---------------------------------------------------------------------------
# Companion states and interactions
# ---------------------------------------------------------------------------


def test_initial_state_is_idle_and_close_destroys_only_overlay():
    root, window, overlay = _make_overlay()
    assert overlay.state == "idle"
    assert overlay.state_label == "Idle"
    assert overlay.ink_count == 0
    assert overlay.capture_exclusion_status == "active"
    assert window.canvas.with_tag("state-idle")
    assert not window.canvas.with_tag("pill")
    assert root.active_timers()
    overlay.close()
    assert overlay.closed
    assert window.destroyed
    assert root.active_timers() == []
    overlay.close()
    overlay.status("Working")
    overlay.draw("highlight", {"x": 1, "y": 2, "w": 10, "h": 10})
    assert overlay.state == "idle"
    assert root.active_timers() == []
    assert overlay.errors == ()


def test_each_status_has_distinct_visuals_and_pill_content():
    root, window, overlay = _make_overlay()
    canvas = window.canvas

    overlay.status("Listening")
    assert overlay.state == "listening"
    assert canvas.with_tag("effect-listening")
    assert _texts(canvas, "pill-caption") == ["Listening"]
    assert not canvas.with_tag("glyph")

    overlay.status("Thinking", "Planning the next step")
    assert overlay.state == "thinking"
    assert canvas.with_tag("effect-thinking")
    assert _texts(canvas, "pill-caption") == ["Thinking"]
    assert _texts(canvas, "pill-detail") == ["Planning the next step"]

    overlay.status("Working", "Opening Notepad")
    assert overlay.state == "working"
    assert canvas.with_tag("effect-working")
    assert _texts(canvas, "pill-caption") == ["Working"]
    assert _texts(canvas, "pill-detail") == ["Opening Notepad"]

    overlay.status("Waiting for you")
    assert overlay.state == "paused"
    assert _texts(canvas, "pill-caption") == ["Waiting for you"]
    glyphs = [i for i in canvas.with_tag("glyph") if "state-paused" in i["tags"]]
    assert len(glyphs) == 2
    assert any(i["opts"].get("fill") == "#f2a600" for i in canvas.with_tag("pill-dot"))

    overlay.status("Paused")
    assert overlay.state == "paused"
    assert any(i["opts"].get("fill") == "#f2a600" for i in canvas.with_tag("body"))
    assert canvas.with_tag("effect-paused")

    overlay.status("Error", "Network unavailable")
    root.advance(80)
    assert overlay.state == "error"
    assert canvas.with_tag("effect-error")
    assert any(
        i["opts"].get("text") == "!" and "state-error" in i["tags"] for i in canvas.items
    )
    assert any(i["opts"].get("fill") == "#e3365a" for i in canvas.with_tag("body"))
    assert _texts(canvas, "pill-detail") == ["Network unavailable"]

    overlay.status("Done", "Opened the document")
    root.advance(80)
    assert overlay.state == "done"
    assert canvas.with_tag("effect-done")
    assert any(
        i["kind"] == "line" and "glyph" in i["tags"] for i in canvas.with_tag("state-done")
    )
    assert any(i["opts"].get("fill") == "#1fa971" for i in canvas.with_tag("body"))
    assert _texts(canvas, "pill-caption") == ["Done"]

    overlay.status("Idle")
    assert overlay.state == "idle"
    assert not canvas.with_tag("pill")
    assert overlay.errors == ()


def test_done_and_error_reset_after_hold_but_new_status_cancels_timer():
    root, _window, overlay = _make_overlay()
    overlay.status("Done", "All set")
    root.advance(100)
    assert overlay.state == "done"
    root.advance(4_100)
    assert overlay.state == "idle"
    assert overlay.state_label == "Idle"
    assert overlay.state_detail == ""

    overlay.status("Error", "No network")
    root.advance(100)
    assert overlay.state == "error"
    root.advance(4_100)
    assert overlay.state == "idle"

    overlay.status("Done")
    root.advance(3_000)
    overlay.status("Working", "Still going")
    root.advance(2_000)
    assert overlay.state == "working"


def test_point_flies_to_global_target_holds_then_cleans_up():
    root, window, overlay = _make_overlay(bounds=ScreenBounds(-1920, 0, 3840, 1080), cursor=(0, 0))
    canvas = window.canvas
    start = overlay.tip
    overlay.point(-500, 300, "Click this button")

    assert canvas.with_tag("point-beacon")
    assert _texts(canvas, "point-label") == ["Click this button"]
    root.advance(300)
    mid = overlay.tip
    assert mid != start and mid != (-500.0, 300.0)
    assert canvas.with_tag("trail")

    root.advance(400)
    assert overlay.tip == (-500.0, 300.0)
    assert canvas.with_tag("ripple")
    assert not canvas.with_tag("trail")
    assert _texts(canvas, "point-label") == ["Click this button"]

    root.advance(4_000)
    assert overlay.tip == (-500.0, 300.0)
    assert _texts(canvas, "point-label") == ["Click this button"]

    root.advance(2_200)
    assert not canvas.with_tag("point-label")
    assert not canvas.with_tag("point-beacon")
    assert not canvas.with_tag("ripple")
    assert overlay.errors == ()


def test_point_without_label_still_marks_target_and_retargeting_works():
    root, window, overlay = _make_overlay(bounds=ScreenBounds(-1920, 0, 3840, 1080), cursor=(0, 0))
    overlay.point(100, 200)
    assert window.canvas.with_tag("point-beacon")
    assert not window.canvas.with_tag("point-label")
    root.advance(150)
    overlay.point(300, 400, "New target")
    root.advance(1_300)
    assert overlay.tip == (300.0, 400.0)
    assert _texts(window.canvas, "point-label") == ["New target"]


def test_draw_shapes_map_into_negative_virtual_desktop_canvas():
    root, window, overlay = _make_overlay(bounds=ScreenBounds(-1920, 0, 3840, 1080))
    canvas = window.canvas
    region = (-1920, 0, 1920, 1080)
    frame = (1280, 720)

    overlay.draw("circle", {"x": 100, "y": 100, "r": 20}, color="#4285ff", region=region, frame_size=frame)
    circle = canvas.with_tag("ink-circle")[0]
    assert circle["coords"] == pytest.approx([120.0, 120.0, 180.0, 180.0])

    overlay.draw(
        "highlight",
        {"x": 10, "y": 20, "w": 100, "h": 50},
        color="#ff0000",
        region=region,
        frame_size=frame,
    )
    highlight = canvas.with_tag("ink-highlight")[0]
    xs = highlight["coords"][0::2]
    ys = highlight["coords"][1::2]
    assert min(xs) == pytest.approx(13.0)
    assert max(xs) == pytest.approx(167.0)
    assert min(ys) == pytest.approx(28.0)
    assert max(ys) == pytest.approx(107.0)
    assert highlight["opts"]["stipple"] == "gray25"
    assert highlight["opts"]["outline"] == "#ff0000"

    overlay.draw(
        "arrow",
        {"x1": 10, "y1": 20, "x2": 100, "y2": 80},
        color="#00aa00",
        region=region,
        frame_size=frame,
    )
    arrow_line = [i for i in canvas.with_tag("ink-arrow") if i["kind"] == "line"][0]
    arrow_head = [i for i in canvas.with_tag("ink-arrow") if i["kind"] == "polygon"][0]
    assert arrow_line["coords"][:2] == pytest.approx([15.0, 30.0])
    assert arrow_head["coords"][:2] == pytest.approx([150.0, 120.0])

    overlay.draw(
        "line",
        {"x1": 20, "y1": 30, "x2": 40, "y2": 50},
        color="#123456",
        region=region,
        frame_size=frame,
    )
    line = canvas.with_tag("ink-line")[0]
    assert line["coords"] == pytest.approx([30.0, 45.0, 60.0, 75.0])

    overlay.draw(
        "text",
        {"x": 100, "y": 100, "w": 100, "h": 40, "text": "Hello"},
        color="#ffffff",
        region=region,
        frame_size=frame,
    )
    assert "Hello" in _texts(canvas, "ink-text")

    overlay.draw(
        "label",
        {"x": 10, "y": 20, "w": 100, "h": 40, "text": "Open"},
        color="#ff6233",
        region=region,
        frame_size=frame,
    )
    assert "Open" in _texts(canvas, "ink-label")

    overlay.draw("rect", {"x": 10, "y": 20, "w": 100, "h": 50}, region=region, frame_size=frame)
    rect = canvas.with_tag("ink-rect")[0]
    assert "dash" in rect["opts"]
    assert overlay.errors == ()


def test_draw_ttl_auto_clear_cap_and_clear_shape():
    root, _window, overlay = _make_overlay()
    overlay.draw("highlight", {"x": 10, "y": 10, "w": 100, "h": 40}, ttl_ms=500)
    assert overlay.ink_count == 1
    root.advance(400)
    assert overlay.ink_count == 1
    root.advance(160)
    assert overlay.ink_count == 0

    overlay.draw("highlight", {"x": 10, "y": 10, "w": 100, "h": 40}, ttl_ms=0)
    assert overlay.ink_count == 0

    for index in range(30):
        overlay.draw(
            "circle",
            {"x": index * 5, "y": 20, "r": 8},
            ttl_ms=5_000,
        )
    assert overlay.ink_count == 24
    overlay.draw("clear", {})
    assert overlay.ink_count == 0


def test_say_types_on_and_dismisses_automatically():
    root, window, overlay = _make_overlay()
    overlay.say("Hello Freefall")
    assert window.canvas.with_tag("bubble")
    first = "".join(_texts(window.canvas, "bubble-text"))
    assert first == "H"

    root.advance(80)
    later = "".join(_texts(window.canvas, "bubble-text"))
    assert len(later) > len(first)
    assert "Hello Freefall".startswith(later)

    root.advance(5_000)
    assert not window.canvas.with_tag("bubble")

    overlay.say("Again")
    assert window.canvas.with_tag("bubble")
    overlay.say("")
    assert not window.canvas.with_tag("bubble")


def test_clear_removes_transients_while_keeping_status():
    root, window, overlay = _make_overlay()
    overlay.status("Working", "Drawing")
    overlay.draw("circle", {"x": 100, "y": 100, "r": 20}, ttl_ms=5_000)
    overlay.point(200, 200, "Here")
    overlay.say("Checking")
    root.advance(100)
    overlay.clear()
    assert overlay.state == "working"
    assert window.canvas.with_tag("pill")
    assert overlay.ink_count == 0
    for tag in ("bubble", "point-label", "point-beacon", "trail", "ripple", "ink"):
        assert not window.canvas.with_tag(tag)
    assert overlay.errors == ()


def test_cross_thread_calls_update_only_during_root_tick():
    root, window, overlay = _make_overlay()
    root_thread = threading.get_ident()
    worker_thread = None

    def worker() -> None:
        nonlocal worker_thread
        worker_thread = threading.get_ident()
        overlay.status("Working", "From worker")
        overlay.draw("highlight", {"x": 50, "y": 60, "w": 80, "h": 30}, ttl_ms=5_000)
        overlay.point(120, 180, "Go here")
        overlay.say("Queued")

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()

    assert worker_thread != root_thread
    assert overlay.state == "idle"
    assert overlay.ink_count == 0
    assert window.canvas.thread_ids <= {root_thread}

    root.advance(20)
    assert overlay.state == "working"
    assert overlay.ink_count == 1
    assert _texts(window.canvas, "point-label") == ["Go here"]
    assert window.canvas.with_tag("bubble")
    assert window.canvas.thread_ids == {root_thread}
    assert overlay.errors == ()


def test_capture_exclusion_and_window_errors_are_reported():
    unsupported = CaptureExclusionReport(
        "unsupported",
        error="WDA_EXCLUDEFROMCAPTURE failed (Windows error 87)",
        winerror=87,
    )
    _root, _window, overlay = _make_overlay(
        capture=unsupported,
        window_errors=["capture exclusion unsupported: WDA_EXCLUDEFROMCAPTURE failed"],
    )
    assert overlay.capture_exclusion_status == "unsupported"
    assert overlay.privacy_status == "unsupported"
    assert "87" in (overlay.capture_exclusion_error or "")
    assert overlay.capture_exclusion.protected is False
    diagnostics = overlay.diagnostics()
    assert diagnostics["capture_exclusion"]["status"] == "unsupported"
    assert diagnostics["capture_exclusion"]["protected"] is False
    assert diagnostics["window_errors"]
    assert overlay.status_report() == diagnostics

    fallback = CaptureExclusionReport(
        "fallback",
        affinity="WDA_MONITOR",
        error="WDA_EXCLUDEFROMCAPTURE failed; WDA_MONITOR fallback is active",
        winerror=87,
    )
    _root2, _window2, overlay2 = _make_overlay(capture=fallback)
    assert overlay2.capture_exclusion_status == "fallback"
    assert overlay2.capture_exclusion.protected is True
    assert overlay2.capture_exclusion.supported is False


def test_labels_and_pill_stay_inside_negative_origin_virtual_screen():
    bounds = ScreenBounds(-1920, -300, 3840, 1080)
    root, window, overlay = _make_overlay(bounds=bounds, cursor=(1900, 750))
    overlay.status("Working", "A long detail " * 20)
    overlay.say("A fairly long sentence that must stay readable near the edge of the virtual desktop.")
    overlay.point(1905, 765, "Edge target label that should flip above the target")
    root.advance(1_300)
    rect = overlay.pill_rect
    assert rect is not None
    left, top, right, bottom = rect
    assert bounds.left <= left < right <= bounds.right
    assert bounds.top <= top < bottom <= bounds.bottom
    for item in window.canvas.items:
        coords = item["coords"]
        if item["kind"] == "text":
            continue
        assert all(-50 <= x <= bounds.width + 50 for x in coords[0::2])
        assert all(-50 <= y <= bounds.height + 50 for y in coords[1::2])
    assert overlay.errors == ()


def test_closed_overlay_ignores_further_commands_and_errors_are_not_raised():
    root, window, overlay = _make_overlay()
    overlay.close()
    overlay.status("Error")
    overlay.point(1, 2, "ignored")
    overlay.draw("circle", {"x": 1, "y": 2, "r": 3})
    overlay.say("ignored")
    overlay.clear()
    root.advance(100)
    assert overlay.closed
    assert overlay.state == "idle"
    assert overlay.ink_count == 0
    assert window.destroyed
    assert overlay.errors == ()


def test_render_tcl_error_closes_window_and_cancels_tick():
    root, window, overlay = _make_overlay()

    def fail_render(_now: float) -> None:
        raise tk.TclError("application has been destroyed")

    overlay._painter.render = fail_render
    overlay.status("Working", "Render failure")

    assert overlay.closed
    assert window.destroyed
    assert not window.alive
    assert root.active_timers() == []
    assert any("render: TclError:" in error for error in overlay.errors)


def test_schedule_tcl_error_closes_window():
    root, window, overlay = _make_overlay()

    def fail_after(*_args: Any, **_kwargs: Any) -> int:
        raise tk.TclError("after failed")

    root.after = fail_after
    root.advance(16)

    assert overlay.closed
    assert window.destroyed
    assert not window.alive
    assert any("after: after failed" in error for error in overlay.errors)


def test_status_unknown_label_shows_neutral_idle_pill():
    _root, window, overlay = _make_overlay()
    overlay.status("Connecting", "Starting the local brain")
    assert overlay.state == "idle"
    assert overlay.state_label == "Connecting"
    assert _texts(window.canvas, "pill-caption") == ["Connecting"]
    assert _texts(window.canvas, "pill-detail") == ["Starting the local brain"]


# ---------------------------------------------------------------------------
# Real Windows hidden-fixture smoke test (no input injection)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform != "win32", reason="Windows overlay smoke test")
def test_windows_hidden_fixture_smoke_hardens_window_without_stealing_focus():
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    entry = tk.Entry(root)
    entry.pack()
    root.update()
    entry.focus_force()
    root.update()
    focus_before = root.focus_get()

    overlay: CompanionOverlay | None = None
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowDisplayAffinity.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    user32.GetWindowDisplayAffinity.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.ShowWindow.restype = ctypes.c_int
    try:
        overlay = CompanionOverlay(root)
        hwnd = overlay.hwnd
        assert hwnd
        # Keep this smoke test hidden so it never flashes a topmost window.
        user32.ShowWindow(hwnd, 0)
        root.update()
        style = int(user32.GetWindowLongPtrW(hwnd, -20)) & 0xFFFFFFFF
        assert style & OVERLAY_EXSTYLE == OVERLAY_EXSTYLE
        assert style & WS_EX_APPWINDOW == 0
        assert style & 0x00000008  # WS_EX_TOPMOST
        assert overlay.transparent is True
        assert str(overlay._window.tk.wm_attributes("-transparentcolor")).lower() == TRANSPARENT_KEY
        if focus_before is not None:
            assert root.focus_get() is focus_before

        report = overlay.capture_exclusion
        assert report.status in ("active", "fallback", "unsupported", "no_window")
        if report.status == "active":
            assert report.affinity == "WDA_EXCLUDEFROMCAPTURE"
            assert report.protected and report.error is None
            affinity = ctypes.c_uint32()
            assert user32.GetWindowDisplayAffinity(hwnd, ctypes.byref(affinity))
            assert affinity.value == WDA_EXCLUDEFROMCAPTURE
        elif report.status == "fallback":
            assert report.protected and report.error
        else:
            assert report.error

        overlay.status("Working", "Hidden smoke")
        overlay.draw(
            "highlight",
            {"x": 20, "y": 20, "w": 120, "h": 40},
            color="#4285ff",
            ttl_ms=1000,
        )
        overlay.point(400, 300, "Smoke target")
        overlay.say("Hidden overlay smoke")
        root.update_idletasks()
        root.update()
        assert overlay.state == "working"
        assert overlay.ink_count == 1
        assert overlay._window.canvas.find_withtag("ink-highlight")
        assert overlay._window.canvas.find_withtag("companion")
        assert overlay._window.canvas.find_withtag("bubble")
        assert overlay.errors == ()
    finally:
        if overlay is not None:
            overlay.close()
        try:
            root.destroy()
        except tk.TclError:
            pass

