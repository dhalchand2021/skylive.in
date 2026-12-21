"""Tests for the Windows native capture session.

Most tests use an injected window_api so they exercise masking, coordinate
mapping, target binding, failure handling and thread safety on any host.  The
Win32-specific tests cover real GDI cleanup and, when a desktop is available,
MSS capture.
"""
from __future__ import annotations

import ctypes
import io
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from PIL import Image

from freefall.types import DisplayGeometry
from freefall.windows_capture import (
    CapturedWindow,
    CaptureError,
    CaptureSession,
    ExcludeWindow,
    _NativeWindowApi,
    _Win32Calls,
    _print_window_rgb,
)


def target(pid: int = 42, creation: int = 1000):
    return SimpleNamespace(pid=pid, creation=creation)


def window(
    hwnd: int = 101,
    pid: int = 42,
    creation: int = 1000,
    rect: tuple[int, int, int, int] = (50, 40, 120, 80),
    **extra,
):
    values = dict(
        hwnd=hwnd,
        pid=pid,
        creation=creation,
        rect=rect,
        visible=True,
        minimized=False,
        cloaked=False,
        on_screen=True,
    )
    values.update(extra)
    return SimpleNamespace(**values)


def display(display_id: int = 1, x: int = 0, y: int = 0, width: int = 400, height: int = 300):
    return DisplayGeometry(
        display_id=display_id,
        x=float(x),
        y=float(y),
        width_pt=float(width),
        height_pt=float(height),
        scale=1.0,
        is_main=display_id == 1,
    )


def decode(frame: dict) -> Image.Image:
    assert isinstance(frame["jpeg"], bytes)
    with Image.open(io.BytesIO(frame["jpeg"])) as image:
        return image.convert("RGB")


def assert_rgb(actual: tuple[int, int, int], expected: tuple[int, int, int], tolerance: int = 24) -> None:
    assert all(abs(a - e) <= tolerance for a, e in zip(actual, expected)), (actual, expected)


def any_pixel(image: Image.Image, predicate) -> bool:
    data = image.convert("RGB").tobytes()
    return any(predicate(data[i], data[i + 1], data[i + 2]) for i in range(0, len(data), 3))


class FakeApi:
    def __init__(
        self,
        displays: list[DisplayGeometry] | None = None,
        desktop: Image.Image | None = None,
    ) -> None:
        self.displays = displays or [display()]
        self.desktop = desktop or Image.new("RGB", (400, 300), (40, 110, 190))
        self.target_valid: bool | object = True
        self.validate_fn = None
        self.windows: list[object] = []
        self.window_results: dict[int, object] = {}
        self.default_window_result: object = None
        self.after_capture_fn = None
        self.verify_owner: bool = True
        self.verify_fn = None
        self.exclude_windows: list[object] = []
        self.display_calls = 0
        self.window_calls: list[int] = []
        self.validate_calls = 0
        self.target_window_calls = 0
        self.close_calls = 0
        self.delay = 0.0
        self._active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def list_displays(self):
        return list(self.displays)

    def _enter(self) -> None:
        with self._lock:
            self._active += 1
            self.max_active = max(self.max_active, self._active)

    def _leave(self) -> None:
        with self._lock:
            self._active -= 1

    def validate_target(self, _target):
        self.validate_calls += 1
        if self.validate_fn is not None:
            return self.validate_fn(_target)
        return self.target_valid

    def target_windows(self, _target):
        self.target_window_calls += 1
        if isinstance(self.windows, Exception):
            raise self.windows
        return list(self.windows)

    def verify_window_owner(self, hwnd, _target):
        if self.verify_fn is not None:
            return self.verify_fn(hwnd, _target)
        return self.verify_owner

    def capture_display(self, _display):
        self._enter()
        try:
            self.display_calls += 1
            if self.delay:
                time.sleep(self.delay)
            if callable(self.desktop):
                return self.desktop(_display)
            return self.desktop.copy()
        finally:
            self._leave()

    def capture_window(self, hwnd, _target=None):
        self._enter()
        try:
            self.window_calls.append(hwnd)
            if self.delay:
                time.sleep(self.delay)
            result = self.window_results.get(hwnd, self.default_window_result)
            if callable(result):
                result = result(hwnd, _target)
            if self.after_capture_fn is not None:
                self.after_capture_fn(hwnd, _target)
            if isinstance(result, Exception):
                raise result
            if isinstance(result, Image.Image):
                return result.copy()
            if isinstance(result, CapturedWindow):
                return CapturedWindow(result.image.copy(), result.bounds, result.hwnd or hwnd)
            return result
        finally:
            self._leave()

    def list_windows(self):
        return list(self.exclude_windows)

    def close(self) -> None:
        self.close_calls += 1


class FakeApiWithoutExclude(FakeApi):
    list_windows = None


def test_full_display_frame_uses_mss_style_capture_and_reports_global_region():
    displays = [
        display(1, 0, 0, 200, 160),
        display(2, -800, 100, 320, 200),
    ]
    image = Image.new("RGB", (320, 200), (80, 140, 220))
    api = FakeApi(displays, image)
    session = CaptureSession(display_index=2, max_edge=1280, jpeg_quality=95, window_api=api)
    session.start()
    session.start()  # idempotent
    frame = session.frame()

    assert frame is not None
    assert set(frame) == {"jpeg", "width", "height", "region", "display", "windows", "owner"}
    assert frame["width"] == 320
    assert frame["height"] == 200
    assert frame["region"] == [-800, 100, 320, 200]
    assert frame["display"] == 2
    assert frame["windows"] == 0
    assert frame["owner"] is None
    assert api.display_calls == 1
    assert_rgb(decode(frame).getpixel((160, 100)), (80, 140, 220))
    session.close()


def test_display_selection_prefers_exact_id_then_uses_one_based_ordinal():
    displays = [display(101, 0, 0, 120, 80), display(102, 200, 0, 140, 90)]
    api = FakeApi(displays, Image.new("RGB", (120, 80), (10, 20, 30)))
    session = CaptureSession(display_index=1, window_api=api)
    frame = session.frame()
    assert frame is not None and frame["display"] == 101
    session.close()

    api2 = FakeApi(displays, Image.new("RGB", (140, 90), (10, 20, 30)))
    session2 = CaptureSession(display_index=102, window_api=api2)
    frame2 = session2.frame()
    assert frame2 is not None and frame2["display"] == 102
    assert frame2["region"] == [200, 0, 140, 90]
    session2.close()


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"private": True}, "bound Target"),
        ({"private": True, "target": "notepad"}, "Target"),
        ({"private": True, "target": 42}, "Target"),
        ({"private": True, "target": SimpleNamespace(pid=42)}, "creation"),
        ({"display_index": 0}, "display_index"),
        ({"max_edge": 0}, "max_edge"),
        ({"jpeg_quality": 0}, "jpeg_quality"),
        ({"jpeg_quality": 101}, "jpeg_quality"),
        ({"exclude_apps": ["   "]}, "empty"),
        ({"exclude_apps": [True]}, "exclude_apps"),
        ({"exclude_apps": [{}]}, "exclude_apps"),
    ],
)
def test_constructor_rejects_invalid_configuration(kwargs, message):
    with pytest.raises(ValueError, match=message):
        CaptureSession(**kwargs)


def test_missing_display_is_a_capture_error():
    api = FakeApi([display(1, 0, 0, 200, 100)])
    session = CaptureSession(display_index=7, window_api=api)
    with pytest.raises(CaptureError, match="display 7"):
        session.start()


def test_private_frame_is_true_window_isolation_and_never_grabs_desktop():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 400, 300)], desktop=Image.new("RGB", (400, 300), (255, 0, 255)))
    api.windows = [window(hwnd=101, rect=(50, 40, 120, 80))]
    api.default_window_result = Image.new("RGB", (120, 80), (10, 200, 30))
    session = CaptureSession(target=tgt, private=True, max_edge=1280, jpeg_quality=95, window_api=api)
    session.start()
    frame = session.frame()

    assert frame is not None
    assert api.display_calls == 0
    assert frame["windows"] == 1
    assert frame["owner"] is tgt
    assert frame["region"] == [42, 32, 136, 96]
    assert frame["display"] == 1
    assert (frame["width"], frame["height"]) == (136, 96)
    image = decode(frame)
    assert image.size == (136, 96)
    assert_rgb(image.getpixel((68, 48)), (10, 200, 30))
    # Padding in the crop stays black; desktop magenta never enters the frame.
    assert max(image.getpixel((2, 2))) <= 18
    assert not any_pixel(image, lambda r, g, b: r > 180 and b > 180)
    session.close()


def test_private_negative_global_origin_and_crop_padding_mapping():
    tgt = target()
    api = FakeApi(displays=[display(2, -1920, -200, 800, 600)])
    api.windows = [window(rect=(-1800, -120, 300, 180))]
    api.default_window_result = Image.new("RGB", (300, 180), (20, 90, 210))
    session = CaptureSession(target=tgt, private=True, jpeg_quality=95, window_api=api)
    frame = session.frame()

    assert frame is not None
    assert frame["region"] == [-1808, -128, 316, 196]
    assert frame["display"] == 2
    image = decode(frame)
    # Window starts 120 px right and 80 px down inside the display/display crop.
    assert_rgb(image.getpixel((120 + 150, 80 + 90)), (20, 90, 210))
    assert max(image.getpixel((3, 3))) <= 18
    assert api.display_calls == 0
    session.close()


def test_private_multi_window_composite_respects_front_to_back_z_order():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 300, 200)])
    front = window(hwnd=2, rect=(40, 40, 100, 100))
    back = window(hwnd=1, rect=(20, 20, 100, 100))
    api.windows = [front, back]  # target_windows order is front first
    api.window_results = {
        2: Image.new("RGB", (100, 100), (220, 20, 20)),
        1: Image.new("RGB", (100, 100), (20, 20, 220)),
    }
    session = CaptureSession(target=tgt, private=True, jpeg_quality=95, window_api=api)
    frame = session.frame()

    assert frame is not None
    assert frame["windows"] == 2
    assert frame["region"] == [12, 12, 136, 136]
    image = decode(frame)
    assert_rgb(image.getpixel((18, 18)), (20, 20, 220))  # only the back window
    assert_rgb(image.getpixel((68, 68)), (220, 20, 20))  # overlap: front wins
    assert_rgb(image.getpixel((118, 118)), (220, 20, 20))  # only the front window
    session.close()


def test_private_resize_keeps_unscaled_global_region_in_metadata():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 800, 600)])
    api.windows = [window(rect=(100, 100, 400, 200))]
    api.default_window_result = Image.new("RGB", (400, 200), (30, 180, 80))
    session = CaptureSession(target=tgt, private=True, max_edge=104, jpeg_quality=90, window_api=api)
    frame = session.frame()

    assert frame is not None
    assert frame["region"] == [92, 92, 416, 216]
    assert (frame["width"], frame["height"]) == (104, 54)
    assert decode(frame).size == (104, 54)
    session.close()


def test_private_frame_passes_existing_privacy_frame_guard_after_resize():
    from freefall.privacy import FrameGuard

    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 800, 600)])
    api.windows = [window(rect=(100, 100, 400, 200))]
    api.default_window_result = Image.new("RGB", (400, 200), (10, 200, 30))
    session = CaptureSession(
        target=tgt, private=True, max_edge=160, jpeg_quality=70, window_api=api
    )
    frame = session.frame()
    assert frame is not None

    rx, ry, rw, rh = frame["region"]
    sx, sy = frame["width"] / rw, frame["height"] / rh
    keep = [
        [
            int((100 - rx) * sx),
            int((100 - ry) * sy),
            int(400 * sx) + 1,
            int(200 * sy) + 1,
        ]
    ]
    guard = FrameGuard(keep, size=(frame["width"], frame["height"]))
    assert guard(frame["jpeg"])
    assert guard.tripped is None
    assert guard.worst <= 0.005
    session.close()


def test_private_clips_window_pixels_at_display_edge_before_compositing():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 200, 150)])
    api.windows = [window(hwnd=7, rect=(150, -20, 100, 80))]
    pixels = Image.new("RGB", (100, 80), (220, 20, 20))
    pixels.paste((20, 220, 20), (0, 0, 100, 20))
    pixels.paste((20, 20, 220), (50, 20, 100, 80))
    api.window_results = {7: pixels}
    session = CaptureSession(target=tgt, private=True, jpeg_quality=95, window_api=api)
    frame = session.frame()

    assert frame is not None
    assert frame["region"] == [142, 0, 58, 68]
    assert (frame["width"], frame["height"]) == (58, 68)
    image = decode(frame)
    # Global (160, 10) is crop-local (18, 10), inside the visible red part.
    assert_rgb(image.getpixel((18, 10)), (220, 20, 20))
    assert_rgb(image.getpixel((45, 30)), (220, 20, 20))
    assert not any_pixel(image, lambda r, g, b: g > 150 or b > 150)
    session.close()


def test_private_minimized_cloaked_offscreen_or_empty_windows_return_none_without_latching():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 200, 150)])
    api.windows = [window(minimized=True)]
    session = CaptureSession(target=tgt, private=True, window_api=api)
    assert session.frame() is None
    assert api.window_calls == []

    api.windows = [window(cloaked=True)]
    assert session.frame() is None
    api.windows = [window(rect=(300, 0, 100, 100))]  # entirely outside display
    assert session.frame() is None
    api.windows = []
    assert session.frame() is None
    assert api.display_calls == 0

    api.windows = [window(hwnd=101, rect=(20, 20, 80, 50))]
    api.default_window_result = Image.new("RGB", (80, 50), (30, 160, 70))
    frame = session.frame()
    assert frame is not None and frame["windows"] == 1
    assert api.display_calls == 0
    session.close()


def test_private_black_failed_or_invalid_windows_fail_closed_then_recover():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 240, 180)])
    api.windows = [window(rect=(20, 20, 80, 50))]
    session = CaptureSession(target=tgt, private=True, window_api=api)

    api.default_window_result = None
    assert session.frame() is None
    api.default_window_result = Image.new("RGB", (80, 50), (0, 0, 0))
    assert session.frame() is None
    api.default_window_result = RuntimeError("PrintWindow failed")
    assert session.frame() is None
    api.default_window_result = Image.new("RGB", (79, 50), (10, 100, 200))
    assert session.frame() is None  # mismatched bounds are rejected
    assert api.display_calls == 0

    api.default_window_result = Image.new("RGB", (80, 50), (10, 100, 200))
    frame = session.frame()
    assert frame is not None and frame["windows"] == 1
    assert api.display_calls == 0
    assert "no usable" not in (session.last_error or "")
    session.close()


def test_private_target_exit_latches_and_never_falls_back_to_desktop():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 240, 180)])
    api.windows = [window(rect=(20, 20, 80, 50))]
    api.default_window_result = Image.new("RGB", (80, 50), (10, 100, 200))
    session = CaptureSession(target=tgt, private=True, window_api=api)
    assert session.frame() is not None

    api.target_valid = False
    assert session.frame() is None
    # Even if a stale/forged API later reports valid again, exit is latched.
    api.target_valid = True
    assert session.frame() is None
    assert api.display_calls == 0
    session.close()


def test_private_pid_reuse_with_new_creation_time_is_rejected_and_latched():
    tgt = target(pid=42, creation=1000)
    api = FakeApi(displays=[display(1, 0, 0, 240, 180)])
    api.current_creation = 1000
    api.validate_fn = lambda t: t.pid == api.windows[0].pid and api.current_creation == t.creation
    api.windows = [window(pid=42, creation=1000, rect=(20, 20, 80, 50))]
    api.default_window_result = Image.new("RGB", (80, 50), (10, 100, 200))
    session = CaptureSession(target=tgt, private=True, window_api=api)
    assert session.frame() is not None

    # Same numeric PID has been reused by a new process.
    api.current_creation = 2000
    api.windows = [window(pid=42, creation=2000, rect=(20, 20, 80, 50))]
    assert session.frame() is None
    api.current_creation = 1000
    assert session.frame() is None  # latched
    assert api.display_calls == 0
    session.close()


def test_private_skips_foreign_windows_returned_by_a_buggy_or_raced_api():
    tgt = target(pid=42, creation=1000)
    api = FakeApi(displays=[display(1, 0, 0, 300, 200)])
    api.windows = [
        window(hwnd=1, pid=99, creation=700, rect=(10, 10, 120, 100)),
        window(hwnd=2, pid=42, creation=999, rect=(10, 10, 120, 100)),
        window(hwnd=3, pid=42, creation=1000, rect=(80, 50, 100, 80)),
    ]
    api.window_results = {
        1: Image.new("RGB", (120, 100), (255, 0, 0)),
        2: Image.new("RGB", (120, 100), (255, 0, 0)),
        3: Image.new("RGB", (100, 80), (0, 200, 0)),
    }
    session = CaptureSession(target=tgt, private=True, jpeg_quality=95, window_api=api)
    frame = session.frame()

    assert frame is not None
    assert frame["windows"] == 1
    assert api.window_calls == [3]
    image = decode(frame)
    assert_rgb(image.getpixel((image.width // 2, image.height // 2)), (0, 200, 0))
    assert not any_pixel(image, lambda r, g, b: r > 180 and g < 80)
    session.close()


def test_private_capture_rejects_window_record_without_owner_pid():
    api = FakeApi(displays=[display(1, 0, 0, 240, 180)])
    api.windows = [window(hwnd=8, pid=None, creation=None, rect=(20, 20, 80, 50))]
    api.default_window_result = Image.new("RGB", (80, 50), (10, 100, 200))
    session = CaptureSession(target=target(), private=True, window_api=api)

    assert session.frame() is None
    assert api.window_calls == []
    session.close()


def test_private_capture_without_native_owner_verifier_requires_record_creation_time():
    api = FakeApi(displays=[display(1, 0, 0, 240, 180)])
    api.verify_window_owner = None
    api.windows = [window(hwnd=8, pid=42, creation=None, rect=(20, 20, 80, 50))]
    api.default_window_result = Image.new("RGB", (80, 50), (10, 100, 200))
    session = CaptureSession(target=target(), private=True, window_api=api)

    assert session.frame() is None
    assert api.window_calls == []
    session.close()


def test_private_window_owner_verification_failure_skips_hwnd():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 300, 200)])
    api.windows = [
        window(hwnd=11, rect=(10, 10, 80, 60)),
        window(hwnd=12, rect=(140, 60, 80, 60)),
    ]
    api.window_results = {
        11: Image.new("RGB", (80, 60), (220, 0, 0)),
        12: Image.new("RGB", (80, 60), (0, 200, 0)),
    }
    api.verify_fn = lambda hwnd, _t: hwnd == 12
    session = CaptureSession(target=tgt, private=True, jpeg_quality=95, window_api=api)
    frame = session.frame()
    assert frame is not None
    assert frame["windows"] == 1
    assert api.window_calls == [12]
    assert not any_pixel(decode(frame), lambda r, g, b: r > 180 and g < 80)
    session.close()


def test_private_validation_race_after_print_discards_captured_frame_and_latches():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 240, 180)])
    api.windows = [window(rect=(20, 20, 80, 50))]
    api.default_window_result = Image.new("RGB", (80, 50), (10, 100, 200))

    def lose_target_after_capture(_hwnd, _target):
        api.target_valid = False

    api.after_capture_fn = lose_target_after_capture
    session = CaptureSession(target=tgt, private=True, window_api=api)
    assert session.frame() is None
    assert session.last_error is not None
    api.target_valid = True
    assert session.frame() is None  # latched by the validation failure
    assert api.display_calls == 0
    session.close()


def test_private_accepts_accessibility_nested_owner_binding_for_hosted_frame():
    tgt = target(pid=42, creation=1000)
    api = FakeApi(displays=[display(1, 0, 0, 300, 200)])
    hosted = SimpleNamespace(
        hwnd=55,
        pid=500,  # ApplicationFrameHost process
        class_name="ApplicationFrameWindow",
        info=SimpleNamespace(
            owner=SimpleNamespace(pid=42, start_time=1000),
            rect=(30, 30, 120, 70),
            on_screen=True,
        ),
    )
    api.windows = [hosted]
    api.default_window_result = Image.new("RGB", (120, 70), (50, 120, 210))
    session = CaptureSession(target=tgt, private=True, jpeg_quality=95, window_api=api)
    frame = session.frame()
    assert frame is not None
    assert frame["windows"] == 1
    assert frame["region"] == [22, 22, 136, 86]
    assert_rgb(decode(frame).getpixel((68, 43)), (50, 120, 210))
    session.close()


def test_private_uses_bounds_returned_with_captured_pixels_and_rejects_mismatch():
    tgt = target()
    api = FakeApi(displays=[display(1, 0, 0, 300, 200)])
    api.windows = [window(hwnd=9, rect=(50, 40, 100, 60))]
    api.window_results = {
        9: CapturedWindow(Image.new("RGB", (100, 60), (40, 170, 90)), (60, 50, 160, 110), 9)
    }
    session = CaptureSession(target=tgt, private=True, jpeg_quality=95, window_api=api)
    frame = session.frame()
    assert frame is not None
    assert frame["region"] == [52, 42, 116, 76]
    assert_rgb(decode(frame).getpixel((58, 38)), (40, 170, 90))
    session.close()

    api.window_results[9] = CapturedWindow(
        Image.new("RGB", (99, 60), (40, 170, 90)), (60, 50, 160, 110), 9
    )
    api2 = FakeApi(displays=[display(1, 0, 0, 300, 200)])
    api2.windows = api.windows
    api2.window_results = api.window_results
    session2 = CaptureSession(target=tgt, private=True, window_api=api2)
    assert session2.frame() is None
    session2.close()


def test_full_exclude_apps_masks_exact_processes_best_effort():
    api = FakeApi(
        displays=[display(1, 0, 0, 120, 100)],
        desktop=Image.new("RGB", (120, 100), (120, 120, 120)),
    )
    api.exclude_windows = [
        ExcludeWindow(
            1, 10, 1, r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            20, 15, 45, 40, "Chrome_WidgetWin_1",
        ),
        ExcludeWindow(
            2, 11, 2, r"C:\Chrome\chrome.exe",
            65, 55, 105, 110, "Chrome_WidgetWin_1",
        ),
        ExcludeWindow(3, 12, 3, r"C:\Microsoft VS Code\Code.exe", 0, 0, 15, 15),
        ExcludeWindow(4, 13, 4, r"C:\Apps\notchrome.exe", 100, 0, 120, 15),
    ]
    session = CaptureSession(
        exclude_apps=["chrome"], jpeg_quality=95, window_api=api
    )
    frame = session.frame()

    assert frame is not None
    assert frame["region"] == [0, 0, 120, 100]
    image = decode(frame)
    # Both exact chrome.exe instances are masked; bottom window is clipped to the display.
    assert max(image.getpixel((32, 27))) <= 18
    assert max(image.getpixel((85, 75))) <= 18
    # "Code.exe" and "notchrome.exe" do not match the exact query "chrome".
    assert_rgb(image.getpixel((7, 7)), (120, 120, 120))
    assert_rgb(image.getpixel((110, 7)), (120, 120, 120))
    session.close()


@pytest.mark.parametrize(
    ("spec", "masked", "kept"),
    [
        ("CODE.EXE", {1, 2}, set()),
        ("code", {1, 2}, set()),
        (r"C:\Microsoft VS Code\Code.exe", {1}, {2}),
        ("pid:11", {2}, {1}),
        (11, {2}, {1}),
        (SimpleNamespace(pid=10, creation=100), {1}, {2}),
    ],
)
def test_full_exclude_apps_exact_name_path_pid_and_target_matching(spec, masked, kept):
    api = FakeApi(
        displays=[display(1, 0, 0, 100, 70)],
        desktop=Image.new("RGB", (100, 70), (110, 140, 170)),
    )
    api.exclude_windows = [
        SimpleNamespace(
            hwnd=1, pid=10, creation=100, executable=r"C:\Microsoft VS Code\Code.exe",
            left=5, top=5, right=45, bottom=35,
        ),
        SimpleNamespace(
            hwnd=2, pid=11, creation=101, executable=r"C:\Other\Code.exe",
            left=55, top=35, right=95, bottom=65,
        ),
    ]
    session = CaptureSession(exclude_apps=[spec], jpeg_quality=95, window_api=api)
    image = decode(session.frame())
    centers = {1: (25, 20), 2: (75, 50)}
    for key in range(1, 3):
        pixel = image.getpixel(centers[key])
        if key in masked:
            assert max(pixel) <= 18, (spec, key, pixel)
        else:
            assert max(abs(a - e) for a, e in zip(pixel, (110, 140, 170))) <= 24, (spec, key, pixel)
    session.close()


def test_exclude_apps_refuses_to_silently_ignore_unsupported_backend():
    api = FakeApiWithoutExclude()
    session = CaptureSession(exclude_apps=["chrome"], window_api=api)
    with pytest.raises(CaptureError, match="exclude_apps"):
        session.start()
    assert api.display_calls == 0


def test_string_exclude_app_is_accepted_as_a_single_exact_query():
    api = FakeApi(
        displays=[display(1, 0, 0, 80, 60)],
        desktop=Image.new("RGB", (80, 60), (100, 100, 100)),
    )
    api.exclude_windows = [
        SimpleNamespace(
            hwnd=1, pid=9, creation=1, executable="chrome.exe",
            left=10, top=10, right=50, bottom=40,
        )
    ]
    session = CaptureSession(exclude_apps="chrome", jpeg_quality=95, window_api=api)
    image = decode(session.frame())
    assert max(image.getpixel((30, 25))) <= 18
    session.close()


def test_close_is_idempotent_releases_backend_and_frames_become_none():
    api = FakeApi(desktop=Image.new("RGB", (400, 300), (10, 20, 30)))
    session = CaptureSession(window_api=api)
    assert session.frame() is not None
    session.close()
    session.stop()
    session.close()
    assert session.closed
    assert api.close_calls == 1
    assert session.frame() is None
    with pytest.raises(CaptureError, match="closed"):
        session.start()


def test_close_during_start_fences_backend_and_reports_closed():
    class BlockingDisplayApi(FakeApi):
        def __init__(self):
            super().__init__()
            self.entering = threading.Event()
            self.release = threading.Event()

        def list_displays(self):
            self.entering.set()
            assert self.release.wait(5)
            return super().list_displays()

    api = BlockingDisplayApi()
    session = CaptureSession(window_api=api)
    errors = []

    def start_session():
        try:
            session.start()
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=start_session)
    worker.start()
    try:
        assert api.entering.wait(5)
        session.close()
        assert api.close_calls == 1
        api.release.set()
        worker.join(5)
        assert not worker.is_alive()
    finally:
        api.release.set()
        worker.join(5)
    assert len(errors) == 1 and isinstance(errors[0], CaptureError)
    assert "closed" in str(errors[0])
    assert session.closed and not session.started
    assert session.frame() is None
    session.close()
    assert api.close_calls == 1


def test_close_fences_lazy_backend_creation_after_start_check(monkeypatch):
    created = []

    class TrackedApi(FakeApi):
        def __init__(self):
            super().__init__()
            created.append(self)

    class PausedStartSession(CaptureSession):
        def __init__(self):
            super().__init__()
            self.entering = threading.Event()
            self.release = threading.Event()

        def _ensure_api(self):
            self.entering.set()
            assert self.release.wait(5)
            return super()._ensure_api()

    monkeypatch.setattr("freefall.windows_capture._NativeWindowApi", TrackedApi)
    session = PausedStartSession()
    errors = []

    def start_session():
        try:
            session.start()
        except BaseException as exc:
            errors.append(exc)

    worker = threading.Thread(target=start_session)
    worker.start()
    try:
        assert session.entering.wait(5)
        session.close()
        session.release.set()
        worker.join(5)
        assert not worker.is_alive()
    finally:
        session.release.set()
        worker.join(5)
    assert created == []
    assert len(errors) == 1 and isinstance(errors[0], CaptureError)
    assert "closed" in str(errors[0])
    assert session.frame() is None


def test_close_during_frame_discards_in_flight_capture():
    class BlockingCaptureApi(FakeApi):
        def __init__(self):
            super().__init__()
            self.entering = threading.Event()
            self.release = threading.Event()

        def capture_display(self, display):
            self.entering.set()
            assert self.release.wait(5)
            return super().capture_display(display)

    api = BlockingCaptureApi()
    session = CaptureSession(window_api=api)
    session.start()
    result = []

    def capture_frame():
        result.append(session.frame())

    worker = threading.Thread(target=capture_frame)
    worker.start()
    try:
        assert api.entering.wait(5)
        session.close()
        assert api.close_calls == 1
        api.release.set()
        worker.join(5)
        assert not worker.is_alive()
    finally:
        api.release.set()
        worker.join(5)
    assert result == [None]
    assert api.close_calls == 1


def test_context_manager_starts_and_closes():
    api = FakeApi(desktop=Image.new("RGB", (400, 300), (10, 20, 30)))
    with CaptureSession(window_api=api) as session:
        assert session.started
        assert session.frame() is not None
    assert session.closed
    assert api.close_calls == 1


def test_concurrent_frame_calls_are_serialized_and_thread_safe():
    api = FakeApi(desktop=Image.new("RGB", (400, 300), (10, 20, 30)))
    api.delay = 0.003
    session = CaptureSession(max_edge=160, window_api=api)
    session.start()

    with ThreadPoolExecutor(max_workers=4) as pool:
        frames = list(pool.map(lambda _i: session.frame(), range(12)))

    assert all(frame is not None for frame in frames)
    assert len(frames) == 12
    assert api.max_active == 1
    assert api.display_calls == 12
    session.close()


class _FakeGdi:
    def __init__(self, ops: list, raw: bytes, *, fail_dib: bool = False, fail_select: bool = False):
        self.ops = ops
        self.buffer = ctypes.create_string_buffer(raw, len(raw))
        self.fail_dib = fail_dib
        self.fail_select = fail_select

    def CreateCompatibleDC(self, _hdc):
        self.ops.append(("create_dc",))
        return 101

    def CreateDIBSection(self, _dc, _bmi, _usage, bits_ptr, _section, _offset):
        self.ops.append(("create_dib",))
        if self.fail_dib:
            return 0
        bits_ptr[0] = ctypes.addressof(self.buffer)
        return 202

    def SelectObject(self, _dc, obj):
        self.ops.append(("select", obj))
        if obj == 202:
            return 0 if self.fail_select else 303
        return 303

    def DeleteObject(self, obj):
        self.ops.append(("delete_object", obj))
        return 1

    def DeleteDC(self, dc):
        self.ops.append(("delete_dc", dc))
        return 1


class _FakeCalls:
    def __init__(self, gdi):
        self.gdi32 = gdi
        self.user32 = SimpleNamespace()


def _raw_2x2() -> bytes:
    return bytes(
        [
            10, 20, 30, 0, 40, 50, 60, 0,
            70, 80, 90, 0, 100, 110, 120, 0,
        ]
    )


def test_print_window_rgb_success_and_gdi_cleanup_order():
    ops: list = []
    calls = _FakeCalls(_FakeGdi(ops, _raw_2x2()))

    def printer(_hwnd, _hdc, flags):
        ops.append(("print", flags))
        return 1

    image = _print_window_rgb(777, 2, 2, calls, print_window=printer)
    assert image is not None
    assert image.size == (2, 2)
    assert image.getpixel((0, 0)) == (30, 20, 10)
    assert image.getpixel((1, 0)) == (60, 50, 40)
    assert image.getpixel((0, 1)) == (90, 80, 70)
    assert image.getpixel((1, 1)) == (120, 110, 100)
    assert ops == [
        ("create_dc",),
        ("create_dib",),
        ("select", 202),
        ("print", 2),  # PW_RENDERFULLCONTENT
        ("select", 303),
        ("delete_object", 202),
        ("delete_dc", 101),
    ]


def test_print_window_rgb_cleans_gdi_on_failure_and_exception():
    for outcome in ("false", "raise"):
        ops: list = []
        calls = _FakeCalls(_FakeGdi(ops, _raw_2x2()))

        def printer(_hwnd, _hdc, _flags, outcome=outcome):
            ops.append(("print", outcome))
            if outcome == "raise":
                raise RuntimeError("boom")
            return 0

        if outcome == "raise":
            with pytest.raises(RuntimeError, match="boom"):
                _print_window_rgb(777, 2, 2, calls, print_window=printer)
        else:
            assert _print_window_rgb(777, 2, 2, calls, print_window=printer) is None
        assert ops[-3:] == [("select", 303), ("delete_object", 202), ("delete_dc", 101)]


def test_print_window_rgb_cleans_dc_when_dib_or_select_fails():
    for kwargs, error in (
        ({"fail_dib": True}, "CreateDIBSection"),
        ({"fail_select": True}, "SelectObject"),
    ):
        ops: list = []
        calls = _FakeCalls(_FakeGdi(ops, _raw_2x2(), **kwargs))
        with pytest.raises(OSError, match=error):
            _print_window_rgb(777, 2, 2, calls, print_window=lambda *_: 1)
        assert ops[-1] == ("delete_dc", 101)
        if kwargs.get("fail_select"):
            assert ("delete_object", 202) in ops


@pytest.mark.skipif(sys.platform != "win32", reason="real Win32 GDI handles are Windows-only")
def test_real_gdi_print_window_releases_all_handles_on_success_and_failure():
    calls = _Win32Calls()
    width, height = 64, 48

    def gui_resources() -> int:
        return int(
            calls.user32.GetGuiResources(
                calls.kernel32.GetCurrentProcess(),
                0,  # GR_GDIOBJECTS
            )
        )

    baseline = gui_resources()
    if baseline <= 0:
        pytest.skip("GetGuiResources is unavailable in this Windows session")

    def paint_white(_hwnd, hdc, _flags):
        # WHITENESS = 0x00FF0062; avoids creating any extra GDI object.
        return calls.gdi32.PatBlt(hdc, 0, 0, width, height, 0x00FF0062)

    for _ in range(20):
        image = _print_window_rgb(0, width, height, calls, print_window=paint_white)
        assert image is not None
        assert image.getpixel((width // 2, height // 2)) == (255, 255, 255)
    assert gui_resources() == baseline

    for _ in range(20):
        assert _print_window_rgb(0, width, height, calls, print_window=lambda *_: 0) is None
    assert gui_resources() == baseline


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_real_hwnd_printwindow_capture_and_process_binding():
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.argtypes = [wintypes.HWND]

    width, height = 220, 90
    hwnd = user32.CreateWindowExW(
        0,
        "STATIC",
        "Freefall Capture Probe",
        0x80000000 | 0x10000000 | 0x00000001,  # WS_POPUP | WS_VISIBLE | SS_CENTER
        -2000,
        -2000,
        width,
        height,
        None,
        None,
        None,
        None,
    )
    if not hwnd:
        pytest.skip("this Windows session cannot create a top-level test window")
    try:
        user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
        user32.UpdateWindow(hwnd)
        time.sleep(0.05)
        native = _NativeWindowApi()
        pid = os.getpid()
        creation, image_path = native._process_info(pid)
        assert creation is not None
        assert image_path.lower().endswith(".exe")
        assert native.verify_window_owner(int(hwnd), SimpleNamespace(pid=pid, creation=creation))
        assert not native.verify_window_owner(
            int(hwnd), SimpleNamespace(pid=pid, creation=creation + 1)
        )
        captured = None
        for _ in range(10):
            captured = native.capture_window(int(hwnd))
            if captured is not None:
                break
            time.sleep(0.05)
        assert captured is not None
        assert captured.image.size == (width, height)
        assert captured.bounds == (-2000, -2000, -2000 + width, -2000 + height)
        # The STATIC control paints a white background, proving PrintWindow
        # returned real window pixels instead of a blank/black DIB.
        assert captured.image.getpixel((width // 2, height // 2))[0] > 200
        assert captured.image.getbbox() == (0, 0, width, height)
    finally:
        user32.DestroyWindow(hwnd)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_native_api_delegates_to_windows_accessibility(monkeypatch):
    calls = []
    tgt = target()
    fake_module = SimpleNamespace(
        validate_target=lambda value: calls.append(("validate", value)) or True,
        target_windows=lambda value: calls.append(("windows", value)) or [],
    )
    monkeypatch.setitem(sys.modules, "freefall.windows_accessibility", fake_module)
    native = _NativeWindowApi()
    assert native.validate_target(tgt) is True
    assert native.target_windows(tgt) == []
    assert calls == [("validate", tgt), ("windows", tgt)]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_private_capture_integrates_real_target_accessibility_and_printwindow():
    from ctypes import wintypes

    from freefall import windows_accessibility as accessibility

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UpdateWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.argtypes = [wintypes.HWND]

    hwnd = user32.CreateWindowExW(
        0,
        "STATIC",
        "Freefall Capture Probe",
        0x80000000 | 0x10000000 | 0x00000001,
        -2000,
        -2000,
        220,
        90,
        None,
        None,
        None,
        None,
    )
    if not hwnd:
        pytest.skip("this Windows session cannot create a top-level test window")
    try:
        user32.ShowWindow(hwnd, 4)
        user32.UpdateWindow(hwnd)
        time.sleep(0.05)
        pid = os.getpid()
        matches = [item for item in accessibility.list_targets() if item.pid == pid]
        if not matches:
            pytest.skip("the accessibility target was not visible in this session")
        real_target = matches[0]
        assert accessibility.validate_target(real_target)

        class IntegrationApi:
            def __init__(self):
                self.native = _NativeWindowApi()

            def list_displays(self):
                # A synthetic physical display that contains the off-screen test
                # window and excludes unrelated desktop windows.
                return [DisplayGeometry(1, -2200.0, -2200.0, 600.0, 500.0, 1.0, True)]

            def validate_target(self, value):
                return accessibility.validate_target(value)

            def target_windows(self, value):
                return accessibility.target_windows(value)

            def verify_window_owner(self, handle, value):
                return self.native.verify_window_owner(handle, value)

            def capture_window(self, handle, value=None):
                return self.native.capture_window(handle, value)

            def close(self):
                return None

        records = accessibility.target_windows(real_target)
        assert any(record["hwnd"] == int(hwnd) and record["pid"] == pid for record in records)

        session = CaptureSession(
            target=real_target,
            private=True,
            display_index=1,
            jpeg_quality=95,
            window_api=IntegrationApi(),
        )
        frame = None
        for _ in range(10):
            frame = session.frame()
            if frame is not None:
                break
            time.sleep(0.05)
        session.close()

        assert frame is not None
        assert frame["owner"] is real_target
        assert frame["windows"] >= 1
        rx, ry, rw, rh = frame["region"]
        assert rx <= -2000 and ry <= -2000
        assert rx + rw >= -1780 and ry + rh >= -1910
        image = decode(frame)
        assert image.size == (frame["width"], frame["height"])
        assert max(image.getpixel((image.width // 2, image.height // 2))) > 200

        invalid = accessibility.Target(
            pid=real_target.pid,
            start_time=real_target.start_time + 1,
            name=real_target.name,
        )
        with pytest.raises(CaptureError):
            CaptureSession(
                target=invalid,
                private=True,
                display_index=1,
                window_api=IntegrationApi(),
            ).start()
    finally:
        user32.DestroyWindow(hwnd)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")
def test_real_mss_full_display_frame_when_desktop_is_available():
    try:
        with CaptureSession(display_index=1, max_edge=160, jpeg_quality=70) as session:
            frame = session.frame()
    except Exception as exc:
        pytest.skip(f"interactive Windows desktop unavailable: {exc}")
    assert frame is not None
    assert frame["owner"] is None
    assert frame["windows"] == 0
    assert len(frame["region"]) == 4
    assert frame["display"] >= 1
    assert max(frame["width"], frame["height"]) <= 160
    assert decode(frame).size == (frame["width"], frame["height"])
