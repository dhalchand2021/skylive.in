"""Windows display/capture/doctor selection. Skipped on other platforms."""

from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_display_number_from_device_name():
    from freefall.capture.displays_win import _display_number

    assert _display_number(r"\\.\DISPLAY1", 9) == 1
    assert _display_number(r"\\.\DISPLAY12", 9) == 12
    assert _display_number("", 4) == 4


def test_windows_displays_and_cursor_are_physical_pixels(monkeypatch):
    from freefall.capture.displays import list_displays, pick_display
    from freefall.capture import displays_win

    displays = list_displays()
    assert displays, "expected at least one Windows display"
    assert displays[0].is_main
    assert all(d.width_pt > 0 and d.height_pt > 0 and d.scale == 1.0 for d in displays)
    picked = pick_display(0)
    assert picked in displays

    # Windows services and non-interactive sessions have no input desktop;
    # GetCursorPos fails there and display auto-selection uses the primary.
    monkeypatch.setattr(displays_win.user32, "GetCursorPos", lambda _point: 0)
    assert displays_win.cursor_position() is None
    assert pick_display(0) == displays[0]


def test_windows_capture_backend_selection():
    from freefall.capture import backends

    assert isinstance(backends.make_backend("auto"), backends.MSSBackend)
    assert isinstance(backends.make_backend("mss"), backends.MSSBackend)
    with pytest.raises(backends.CaptureError, match="macOS-only"):
        backends.make_backend("sck")


def test_windows_doctor_permission_rows_need_no_macos_fixes():
    from freefall.cli import _perm_checks_windows

    rows = _perm_checks_windows()
    names = [name for name, _status, _why in rows]
    assert names == ["Interactive desktop", "Displays", "Screen capture", "Input hooks",
                     "Input injection", "Microphone privacy", "Microphone"]
    assert "Screen Recording" not in names and "Accessibility" not in names
    assert dict((name, status) for name, status, _why in rows)["Input injection"] in {"limited", "MISSING"}
