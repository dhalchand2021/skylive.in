"""macOS 13 capture: no SCScreenshotManager, so `auto` falls back to mss, or to
the Quartz backend when apps must be left out. Fake Quartz, AppKit and
ScreenCaptureKit modules: runs on any OS, captures nothing."""

from __future__ import annotations

import sys
import types

import pytest

from freefall.capture import backends
from freefall.capture.backends import CaptureError, MSSBackend, QuartzBackend, SCKBackend, make_backend
from freefall.types import DisplayGeometry

DISPLAY = DisplayGeometry(display_id=1, x=0, y=0, width_pt=4, height_pt=2, scale=1.0)
# Front to back: a private app's window, a normal window, the desktop.
WINDOWS = [
    {"kCGWindowNumber": 11, "kCGWindowOwnerPID": 501},
    {"kCGWindowNumber": 12, "kCGWindowOwnerPID": 502},
    {"kCGWindowNumber": 13, "kCGWindowOwnerPID": 77},
]


class FakeImage:
    def __init__(self, width: int, height: int):
        self.width, self.height = width, height
        self.data = bytes([10, 20, 30, 255]) * (width * height)  # BGRA


class FakeApp:
    def __init__(self, bundle_id: str, pid: int):
        self._bundle_id, self._pid = bundle_id, pid

    def bundleIdentifier(self):
        return self._bundle_id

    def processIdentifier(self):
        return self._pid


@pytest.fixture
def quartz(monkeypatch):
    """Install the fakes and return the list of capture calls made."""
    calls: list[tuple] = []
    q = types.ModuleType("Quartz")
    q.kCGWindowListOptionOnScreenOnly = 1
    q.kCGNullWindowID = 0
    q.kCGWindowImageDefault = 0
    q.kCGWindowNumber = "kCGWindowNumber"
    q.kCGWindowOwnerPID = "kCGWindowOwnerPID"
    q.image = FakeImage(4, 2)
    q.CGRectMake = lambda x, y, w, h: (x, y, w, h)
    q.CGWindowListCopyWindowInfo = lambda option, relative: list(WINDOWS)

    def from_array(rect, ids, option):
        calls.append(("array", rect, ids))
        return q.image

    def whole_screen(rect, option, relative, image_option):
        calls.append(("screen", rect))
        return q.image

    q.CGWindowListCreateImageFromArray = from_array
    q.CGWindowListCreateImage = whole_screen
    q.CGImageGetWidth = lambda image: image.width
    q.CGImageGetHeight = lambda image: image.height
    q.CGImageGetBytesPerRow = lambda image: image.width * 4
    q.CGImageGetDataProvider = lambda image: image
    q.CGDataProviderCopyData = lambda image: image.data

    apps = [FakeApp("com.example.private", 501), FakeApp("com.example.editor", 502), FakeApp(None, 77)]
    workspace = types.SimpleNamespace(runningApplications=lambda: apps)
    appkit = types.ModuleType("AppKit")
    appkit.NSWorkspace = types.SimpleNamespace(sharedWorkspace=lambda: workspace)

    monkeypatch.setitem(sys.modules, "Quartz", q)
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    # ScreenCaptureKit as macOS 13 has it: the framework, without the screenshot class.
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", types.ModuleType("ScreenCaptureKit"))
    monkeypatch.setattr(backends.sys, "platform", "darwin")
    return types.SimpleNamespace(calls=calls, module=q)


def test_sck_backend_refuses_without_the_screenshot_manager(quartz):
    with pytest.raises(CaptureError, match="macOS 14"):
        SCKBackend()


def test_auto_with_excluded_apps_picks_quartz(quartz):
    backend = make_backend("auto", ["com.example.private"])
    assert isinstance(backend, QuartzBackend)
    assert backend.exclude == {"com.example.private"}


def test_auto_without_excluded_apps_keeps_mss(quartz, monkeypatch):
    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(MSS=object))
    assert isinstance(make_backend("auto"), MSSBackend)


def test_quartz_can_be_asked_for_by_name(quartz):
    assert isinstance(make_backend("quartz"), QuartzBackend)


def test_grab_leaves_out_the_excluded_apps_windows(quartz):
    img = QuartzBackend(["com.example.private"]).grab(DISPLAY, max_edge=1280)
    assert quartz.calls == [("array", (0, 0, 4, 2), (12, 13))]
    assert img.size == (4, 2) and img.mode == "RGB"
    assert img.getpixel((0, 0)) == (30, 20, 10)  # BGRA in, RGB out


def test_grab_without_exclusions_takes_the_whole_screen(quartz):
    QuartzBackend().grab(DISPLAY, max_edge=1280)
    assert quartz.calls == [("screen", (0, 0, 4, 2))]


def test_grab_scales_down_to_the_longest_edge(quartz):
    quartz.module.image = FakeImage(8, 4)
    assert QuartzBackend().grab(DISPLAY, max_edge=4).size == (4, 2)


def test_no_image_is_a_capture_error(quartz):
    quartz.module.image = None
    with pytest.raises(CaptureError, match="Screen Recording"):
        QuartzBackend().grab(DISPLAY, max_edge=1280)
