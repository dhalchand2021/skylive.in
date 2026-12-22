"""Transparent Windows companion overlay for Freefall.

The overlay is a borderless, click-through, no-activate Tk toplevel that
spans the Windows virtual desktop in physical pixels.  Global coordinates
come from the session in physical pixels; Windows secondary monitors may
therefore have negative origins.  Ink coordinates may instead be screenshot
pixels, in which case ``region`` (global ``[x, y, w, h]``) and ``frame_size``
(screenshot ``[w, h]``) map them to global physical pixels.

Window hardening uses Win32 extended styles
(``WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW``)
plus Tk's ``-transparentcolor``.  The wrapper HWND is excluded from screen
capture with ``SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)``.  When that
is unavailable, ``WDA_MONITOR`` is tried as a reported fallback; any failure
is kept on ``CompanionOverlay.capture_exclusion`` and never swallowed.
"""
from __future__ import annotations

import ctypes
import math
import queue
import re
import sys
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

try:  # Keep pure mapping helpers importable in environments without Tk.
    import tkinter as tk
except Exception:  # pragma: no cover - depends on the Python installation
    tk = None  # type: ignore[assignment]

__all__ = [
    "CaptureExclusionReport",
    "CompanionOverlay",
    "DEFAULT_INK_COLOR",
    "OVERLAY_EXSTYLE",
    "STATES",
    "ScreenBounds",
    "TRANSPARENT_KEY",
    "WDA_EXCLUDEFROMCAPTURE",
    "WDA_MONITOR",
    "dpi_to_scale",
    "map_draw_params",
    "map_frame_point",
    "normalize_color",
    "normalize_draw_shape",
    "normalize_status_text",
]


TRANSPARENT_KEY = "#010203"
DEFAULT_INK_COLOR = "#4285ff"
MAX_INK_ITEMS = 24
TICK_MS = 16
GUIDE_HOLD_S = 6.0
DONE_HOLD_S = 4.0
ERROR_HOLD_S = 4.0

STATES = ("idle", "listening", "thinking", "working", "paused", "error", "done")

WDA_NONE = 0x00000000
WDA_MONITOR = 0x00000001
WDA_EXCLUDEFROMCAPTURE = 0x00000011

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
OVERLAY_EXSTYLE = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
SWP_NOOWNERZORDER = 0x0200

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

# Palette mirrors the macOS companion (warm canopy orange, sky blue, amber,
# crimson and landed green) while remaining readable on Windows surfaces.
CANOPY = "#ff6233"
CANOPY_HI = "#ff8f61"
CANOPY_DEEP = "#e34a1c"
SKY = "#5e9bff"
HOLD = "#f2a600"
HOLD_HI = "#ffc64d"
HOLD_DEEP = "#d48a00"
CUTAWAY = "#e3365a"
CUTAWAY_HI = "#ff6b86"
CUTAWAY_DEEP = "#bd2244"
LANDED = "#1fa971"
LANDED_HI = "#45d79b"
LANDED_DEEP = "#14845b"
SURFACE = "#1d1f26"
SURFACE_BORDER = "#454c5c"
TEXT = "#f5f7fb"
TEXT_MUTED = "#aeb5c4"
WHITE = "#ffffff"
DARK_TEXT = "#101216"


@dataclass(frozen=True)
class ScreenBounds:
    """Virtual desktop bounds in physical pixels (left/top may be negative)."""

    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height

    def to_local(self, x: float, y: float) -> tuple[float, float]:
        return x - self.left, y - self.top

    def to_global(self, x: float, y: float) -> tuple[float, float]:
        return x + self.left, y + self.top

    def as_dict(self) -> dict[str, int]:
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class CaptureExclusionReport:
    """Outcome of trying to keep the overlay out of screen capture.

    ``status`` is ``active`` (WDA_EXCLUDEFROMCAPTURE), ``fallback``
    (WDA_MONITOR after the primary API failed), ``unsupported``,
    ``unsupported_platform`` or ``no_window``.  The last three are never
    silent: ``error`` and, where available, ``winerror`` carry the details.
    """

    status: str
    affinity: str | None = None
    error: str | None = None
    winerror: int | None = None

    @property
    def supported(self) -> bool:
        return self.status == "active"

    @property
    def protected(self) -> bool:
        return self.status in ("active", "fallback")

    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "supported": self.supported,
            "protected": self.protected,
            "affinity": self.affinity,
            "error": self.error,
            "winerror": self.winerror,
        }


@dataclass
class _Flight:
    x0: float
    y0: float
    x1: float
    y1: float
    start: float
    duration: float
    lift: float


@dataclass
class _Ink:
    shape: str
    geometry: dict[str, Any]
    color: str
    ttl_ms: float
    created: float
    expires: float


@dataclass
class _Bubble:
    text: str
    start: float
    expires: float
    typed_duration: float


_HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_STATUS_ALIASES: dict[str, tuple[str, str]] = {
    "idle": ("idle", "Idle"),
    "ready": ("idle", "Idle"),
    "listening": ("listening", "Listening"),
    "thinking": ("thinking", "Thinking"),
    "working": ("working", "Working"),
    "running": ("working", "Working"),
    "paused": ("paused", "Paused"),
    "waiting": ("paused", "Waiting for you"),
    "waiting for you": ("paused", "Waiting for you"),
    "error": ("error", "Error"),
    "failed": ("error", "Error"),
    "done": ("done", "Done"),
    "complete": ("done", "Done"),
    "completed": ("done", "Done"),
}
_SHAPE_ALIASES = {
    "circle": "circle",
    "ellipse": "circle",
    "rect": "rect",
    "rectangle": "rect",
    "highlight": "highlight",
    "arrow": "arrow",
    "line": "line",
    "text": "text",
    "label": "label",
    "clear": "clear",
}
_PALETTE: dict[str, tuple[str, str, str, str, str]] = {
    # body, highlight, deep, accent/dot, effect
    "idle": (CANOPY, CANOPY_HI, CANOPY_DEEP, CANOPY, CANOPY_HI),
    "listening": (CANOPY, CANOPY_HI, CANOPY_DEEP, SKY, SKY),
    "thinking": (CANOPY, CANOPY_HI, CANOPY_DEEP, SKY, "#cfe3ff"),
    "working": (CANOPY_DEEP, CANOPY, "#c84118", CANOPY, CANOPY_HI),
    "paused": (HOLD, HOLD_HI, HOLD_DEEP, HOLD, HOLD_HI),
    "error": (CUTAWAY, CUTAWAY_HI, CUTAWAY_DEEP, CUTAWAY, CUTAWAY_HI),
    "done": (LANDED, LANDED_HI, LANDED_DEEP, LANDED, LANDED_HI),
}


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number")
    return number


def _param_number(params: Mapping[str, Any], key: str) -> float:
    if key not in params or params[key] is None:
        raise ValueError(f"missing {key}")
    return _finite_number(params[key], key)


def _optional_param_number(params: Mapping[str, Any], key: str) -> float | None:
    if key not in params or params[key] is None:
        return None
    return _finite_number(params[key], key)


def normalize_status_text(label: Any) -> tuple[str, str]:
    """Map a protocol/UI label to ``(state, display_label)``."""

    raw = "" if label is None else str(label).strip()
    key = " ".join(raw.lower().replace("_", " ").split())
    if not key:
        return "idle", "Idle"
    if key in _STATUS_ALIASES:
        return _STATUS_ALIASES[key]
    return "idle", raw[:160]


def normalize_draw_shape(shape: Any) -> str:
    if not isinstance(shape, str):
        raise ValueError("shape must be a string")
    normalized = _SHAPE_ALIASES.get(shape.strip().lower())
    if normalized is None:
        raise ValueError(f"unsupported draw shape {shape!r}")
    return normalized


def normalize_color(value: Any, default: str = DEFAULT_INK_COLOR) -> str:
    """Return a Tk-safe ``#rrggbb`` colour, falling back to *default*."""

    if not isinstance(value, str):
        return default
    raw = value.strip()
    if not _HEX_COLOR.fullmatch(raw):
        return default
    hexdigits = raw[1:]
    if len(hexdigits) == 3:
        hexdigits = "".join(ch * 2 for ch in hexdigits)
    elif len(hexdigits) == 8:
        hexdigits = hexdigits[:6]
    normalized = "#" + hexdigits.lower()
    if normalized == TRANSPARENT_KEY:
        return default
    return normalized


def _contrast_text(color: str) -> str:
    rgb = [int(color[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    luminance = 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
    return DARK_TEXT if luminance > 0.55 else WHITE


def _parse_region(region: Any) -> tuple[float, float, float, float] | None:
    if region is None:
        return None
    if isinstance(region, Mapping):
        x = _finite_number(region.get("x"), "region.x")
        y = _finite_number(region.get("y"), "region.y")
        w_value = region.get("w", region.get("width"))
        h_value = region.get("h", region.get("height"))
        w = _finite_number(w_value, "region.w")
        h = _finite_number(h_value, "region.h")
    elif isinstance(region, (str, bytes, bytearray)) or not isinstance(region, Sequence):
        raise ValueError("region must be [x, y, w, h]")
    else:
        if len(region) != 4:
            raise ValueError("region must contain four numbers")
        x, y, w, h = (_finite_number(v, "region") for v in region)
    if w <= 0 or h <= 0:
        raise ValueError("region width and height must be positive")
    return x, y, w, h


def _parse_frame_size(frame_size: Any) -> tuple[float, float] | None:
    if frame_size is None:
        return None
    if isinstance(frame_size, Mapping):
        w_value = frame_size.get("w", frame_size.get("width"))
        h_value = frame_size.get("h", frame_size.get("height"))
        w = _finite_number(w_value, "frame_size.w")
        h = _finite_number(h_value, "frame_size.h")
    elif isinstance(frame_size, (str, bytes, bytearray)) or not isinstance(frame_size, Sequence):
        raise ValueError("frame_size must be [w, h]")
    else:
        if len(frame_size) != 2:
            raise ValueError("frame_size must contain two numbers")
        w, h = (_finite_number(v, "frame_size") for v in frame_size)
    if w <= 0 or h <= 0:
        raise ValueError("frame_size width and height must be positive")
    return w, h


def _frame_transform(
    region: Any, frame_size: Any
) -> tuple[float, float, float, float]:
    """Return ``(origin_x, origin_y, scale_x, scale_y)``.

    With both inputs, screenshot pixels scale into the global region.  A
    region without a frame size translates only; a frame size without a
    region has no global extent to scale into and is therefore identity.
    """

    reg = _parse_region(region)
    frame = _parse_frame_size(frame_size)
    if reg is not None and frame is not None:
        rx, ry, rw, rh = reg
        fw, fh = frame
        return rx, ry, rw / fw, rh / fh
    if reg is not None:
        return reg[0], reg[1], 1.0, 1.0
    return 0.0, 0.0, 1.0, 1.0


def map_frame_point(
    x: Any,
    y: Any,
    region: Any = None,
    frame_size: Any = None,
) -> tuple[float, float]:
    """Map a screenshot pixel coordinate to global physical pixels."""

    px = _finite_number(x, "x")
    py = _finite_number(y, "y")
    ox, oy, sx, sy = _frame_transform(region, frame_size)
    return ox + px * sx, oy + py * sy


def map_draw_params(
    shape: Any,
    params: Mapping[str, Any],
    region: Any = None,
    frame_size: Any = None,
) -> dict[str, Any]:
    """Validate and map ``ink.draw`` parameters into global physical pixels.

    Supported forms:

    * ``circle``: ``x, y, r`` (centre and radius) or ``x, y, w, h`` (bounding
      box from its top-left).  A radial circle uses the geometric mean of the
      two axis scales so it stays circular.
    * ``rect`` / ``highlight``: ``x, y, w, h``.
    * ``arrow`` / ``line``: ``x1, y1, x2, y2``.
    * ``text`` / ``label``: ``x, y`` with optional ``w, h`` and ``text``.
    * ``clear``: no geometry.
    """

    normalized = normalize_draw_shape(shape)
    if not isinstance(params, Mapping):
        raise ValueError("params must be a mapping")
    if normalized == "clear":
        return {}

    ox, oy, sx, sy = _frame_transform(region, frame_size)

    def px(key: str) -> float:
        return ox + _param_number(params, key) * sx

    def py(key: str) -> float:
        return oy + _param_number(params, key) * sy

    if normalized == "circle":
        w_value = _optional_param_number(params, "w")
        h_value = _optional_param_number(params, "h")
        r_value = _optional_param_number(params, "r")
        if w_value is None and h_value is None:
            if r_value is None:
                raise ValueError("circle needs r or w/h")
            if r_value <= 0:
                raise ValueError("circle radius must be positive")
            radius_scale = math.sqrt(sx * sy)
            return {"x": px("x"), "y": py("y"), "r": r_value * radius_scale}
        if w_value is None:
            w_value = (2.0 * r_value) if r_value is not None else h_value
        if h_value is None:
            h_value = (2.0 * r_value) if r_value is not None else w_value
        assert w_value is not None and h_value is not None
        if w_value <= 0 or h_value <= 0:
            raise ValueError("circle width and height must be positive")
        return {
            "x": px("x"),
            "y": py("y"),
            "w": w_value * sx,
            "h": h_value * sy,
        }

    if normalized in ("rect", "highlight"):
        w_value = _param_number(params, "w")
        h_value = _param_number(params, "h")
        if w_value <= 0 or h_value <= 0:
            raise ValueError(f"{normalized} width and height must be positive")
        return {
            "x": px("x"),
            "y": py("y"),
            "w": w_value * sx,
            "h": h_value * sy,
        }

    if normalized in ("arrow", "line"):
        return {
            "x1": px("x1"),
            "y1": py("y1"),
            "x2": px("x2"),
            "y2": py("y2"),
        }

    # text / label
    result: dict[str, Any] = {"x": px("x"), "y": py("y")}
    w_value = _optional_param_number(params, "w")
    h_value = _optional_param_number(params, "h")
    if w_value is not None:
        if w_value < 0:
            raise ValueError("text width cannot be negative")
        result["w"] = w_value * sx
    if h_value is not None:
        if h_value < 0:
            raise ValueError("text height cannot be negative")
        result["h"] = h_value * sy
    text_value = params.get("text", params.get("label", ""))
    result["text"] = "" if text_value is None else str(text_value)
    return result


def dpi_to_scale(dpi: Any) -> float:
    """Convert a monitor DPI value into a UI scale clamped to 1.0..4.0."""

    value = _finite_number(dpi, "dpi")
    if value <= 0:
        raise ValueError("dpi must be positive")
    return min(4.0, max(1.0, value / 96.0))


def _validate_ttl_ms(ttl_ms: Any) -> float:
    if ttl_ms is None:
        return 1200.0
    if isinstance(ttl_ms, bool) or not isinstance(ttl_ms, (int, float)):
        raise ValueError("ttl_ms must be a non-negative number")
    value = float(ttl_ms)
    if not math.isfinite(value) or value < 0:
        raise ValueError("ttl_ms must be a non-negative number")
    return value


def _rounded_rect_points(
    x1: float, y1: float, x2: float, y2: float, radius: float, steps: int = 5
) -> list[float]:
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    radius = max(0.0, min(radius, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if radius < 0.5:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    points: list[float] = []
    corners = (
        (x1 + radius, y1 + radius, math.pi, 1.5 * math.pi),
        (x2 - radius, y1 + radius, 1.5 * math.pi, 2.0 * math.pi),
        (x2 - radius, y2 - radius, 0.0, 0.5 * math.pi),
        (x1 + radius, y2 - radius, 0.5 * math.pi, math.pi),
    )
    for cx, cy, start, end in corners:
        for index in range(steps + 1):
            angle = start + (end - start) * index / steps
            points.extend((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


def _drop_polygon_points(
    tip_x: float,
    tip_y: float,
    scale: float,
    *,
    factor: float = 1.0,
    offset_y: float = 0.0,
    steps: int = 28,
) -> list[float]:
    """The Freefall drop: a tangent tip at ``(tip_x, tip_y)`` and a round body."""

    center_x = tip_x + 13.0 * scale
    center_y = tip_y + 13.0 * scale + offset_y
    radius = 9.0 * scale * factor
    distance = 13.0 * math.sqrt(2.0) * scale * factor
    tip_poly_x = center_x - 13.0 * scale * factor
    tip_poly_y = center_y - 13.0 * scale * factor
    if distance <= radius:
        return [center_x - radius, center_y, center_x + radius, center_y]
    direction = math.atan2(-13.0, -13.0)
    half = math.acos(radius / distance)
    start = direction + half
    sweep = 2.0 * math.pi - 2.0 * half
    points = [tip_poly_x, tip_poly_y]
    for index in range(steps + 1):
        angle = start + sweep * index / steps
        points.extend((center_x + radius * math.cos(angle), center_y + radius * math.sin(angle)))
    return points


def _flatten_rect(x: float, y: float, w: float, h: float) -> tuple[float, float, float, float]:
    if w < 0:
        x, w = x + w, -w
    if h < 0:
        y, h = y + h, -h
    return x, y, x + w, y + h


class _Win32Api:
    """Lazy ctypes bindings used only on Windows and only when an overlay exists."""

    def __init__(self) -> None:
        from ctypes import wintypes

        self.wintypes = wintypes
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32 = self.user32
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND
        get_long = getattr(user32, "GetWindowLongPtrW", None)
        set_long = getattr(user32, "SetWindowLongPtrW", None)
        if get_long is None or set_long is None:  # 32-bit Windows exports the Long variants.
            get_long = user32.GetWindowLongW
            set_long = user32.SetWindowLongW
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        set_long.restype = ctypes.c_ssize_t
        self._get_long = get_long
        self._set_long = set_long
        user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        user32.GetCursorPos.restype = wintypes.BOOL
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HMONITOR

        self.shcore = None
        try:
            shcore = ctypes.WinDLL("shcore", use_last_error=True)
            shcore.GetDpiForMonitor.argtypes = [
                wintypes.HMONITOR,
                ctypes.c_int,
                ctypes.POINTER(wintypes.UINT),
                ctypes.POINTER(wintypes.UINT),
            ]
            shcore.GetDpiForMonitor.restype = ctypes.c_long
            self.shcore = shcore
        except OSError:
            self.shcore = None
        self._cursor_unavailable_until = 0.0
        self._dpi_cache: dict[int, float] = {}

    def parent_hwnd(self, hwnd: int) -> int:
        return int(self.user32.GetParent(int(hwnd)) or 0)

    def get_exstyle(self, hwnd: int) -> int:
        return int(self._get_long(int(hwnd), GWL_EXSTYLE))

    def set_exstyle(self, hwnd: int, value: int) -> tuple[bool, int]:
        ctypes.set_last_error(0)
        previous = self._set_long(int(hwnd), GWL_EXSTYLE, int(value))
        error = ctypes.get_last_error()
        if not previous and error:
            return False, int(error)
        return True, 0

    def set_topmost_bounds(self, hwnd: int, bounds: ScreenBounds) -> tuple[bool, int]:
        flags = SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW | SWP_NOOWNERZORDER
        ctypes.set_last_error(0)
        ok = bool(
            self.user32.SetWindowPos(
                int(hwnd),
                self.wintypes.HWND(-1),
                bounds.left,
                bounds.top,
                bounds.width,
                bounds.height,
                flags,
            )
        )
        return ok, 0 if ok else int(ctypes.get_last_error())

    def set_affinity(self, hwnd: int, value: int) -> tuple[bool, int]:
        ctypes.set_last_error(0)
        ok = bool(self.user32.SetWindowDisplayAffinity(int(hwnd), int(value)))
        return ok, 0 if ok else int(ctypes.get_last_error())

    def system_metrics_bounds(self) -> ScreenBounds | None:
        left = int(self.user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
        top = int(self.user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
        width = int(self.user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
        height = int(self.user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
        if width <= 0 or height <= 0:
            return None
        return ScreenBounds(left, top, width, height)

    def cursor_position(self) -> tuple[float, float] | None:
        now = time.monotonic()
        if now < self._cursor_unavailable_until:
            return None
        point = self.wintypes.POINT()
        ctypes.set_last_error(0)
        if not self.user32.GetCursorPos(ctypes.byref(point)):
            self._cursor_unavailable_until = now + 1.0
            return None
        return float(point.x), float(point.y)

    def dpi_at(self, x: float, y: float) -> float | None:
        if self.shcore is None:
            return None
        try:
            point = self.wintypes.POINT(int(round(x)), int(round(y)))
            monitor = int(self.user32.MonitorFromPoint(point, 2))
            if not monitor:
                return None
            cached = self._dpi_cache.get(monitor)
            if cached is not None:
                return cached
            dpi_x = self.wintypes.UINT()
            dpi_y = self.wintypes.UINT()
            result = self.shcore.GetDpiForMonitor(
                monitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
            )
            if result != 0 or dpi_x.value <= 0:
                return None
            scale = dpi_to_scale(dpi_x.value)
            self._dpi_cache[monitor] = scale
            return scale
        except Exception:
            return None


_WIN32_API: _Win32Api | None = None
_WIN32_API_LOCK = threading.Lock()


def _win32_api() -> _Win32Api:
    global _WIN32_API
    if _WIN32_API is None:
        with _WIN32_API_LOCK:
            if _WIN32_API is None:
                _WIN32_API = _Win32Api()
    return _WIN32_API


def _enable_capture_exclusion(
    hwnd: int | None,
    *,
    api: Any = None,
    platform: str | None = None,
) -> CaptureExclusionReport:
    """Try WDA_EXCLUDEFROMCAPTURE, then a reported WDA_MONITOR fallback."""

    active_platform = sys.platform if platform is None else platform
    if active_platform != "win32":
        return CaptureExclusionReport(
            "unsupported_platform",
            error="SetWindowDisplayAffinity requires Windows",
        )
    if not hwnd:
        return CaptureExclusionReport("no_window", error="overlay window handle is unavailable")
    if api is None:
        try:
            affinity_api = _win32_api()
        except Exception as exc:
            return CaptureExclusionReport(
                "unsupported",
                error=f"SetWindowDisplayAffinity unavailable: {exc}",
            )
    else:
        affinity_api = api
    ok, primary_error = affinity_api.set_affinity(int(hwnd), WDA_EXCLUDEFROMCAPTURE)
    if ok:
        return CaptureExclusionReport(
            "active",
            affinity="WDA_EXCLUDEFROMCAPTURE",
            winerror=0,
        )
    fallback_ok, fallback_error = affinity_api.set_affinity(int(hwnd), WDA_MONITOR)
    if fallback_ok:
        return CaptureExclusionReport(
            "fallback",
            affinity="WDA_MONITOR",
            error=(
                f"WDA_EXCLUDEFROMCAPTURE failed (Windows error {primary_error}); "
                "WDA_MONITOR fallback is active"
            ),
            winerror=int(primary_error),
        )
    return CaptureExclusionReport(
        "unsupported",
        affinity=None,
        error=(
            f"WDA_EXCLUDEFROMCAPTURE failed (Windows error {primary_error}); "
            f"WDA_MONITOR fallback failed (Windows error {fallback_error})"
        ),
        winerror=int(fallback_error),
    )


def _virtual_screen_bounds(root: Any) -> ScreenBounds:
    """Physical virtual-desktop bounds, including negative monitor origins."""

    if sys.platform == "win32":
        try:
            from .capture.displays_win import list_displays

            displays = list_displays()
            if displays:
                left = int(round(min(d.x for d in displays)))
                top = int(round(min(d.y for d in displays)))
                right = int(round(max(d.x + d.width_pt for d in displays)))
                bottom = int(round(max(d.y + d.height_pt for d in displays)))
                if right > left and bottom > top:
                    return ScreenBounds(left, top, right - left, bottom - top)
        except Exception:
            pass
        try:
            bounds = _win32_api().system_metrics_bounds()
            if bounds is not None:
                return bounds
        except Exception:
            pass
    try:
        width = int(root.winfo_screenwidth())
        height = int(root.winfo_screenheight())
        if width > 0 and height > 0:
            return ScreenBounds(0, 0, width, height)
    except Exception:
        pass
    return ScreenBounds(0, 0, 1920, 1080)


def _choose_font_family(root: Any) -> str:
    try:
        from tkinter import font as tkfont

        families = set(tkfont.families(root))
        for candidate in ("Segoe UI", "Segoe UI Variable Text", "Microsoft YaHei UI", "TkDefaultFont"):
            if candidate in families:
                return candidate
    except Exception:
        pass
    return "Segoe UI"


class _TkOverlayWindow:
    """Production Tk toplevel plus Win32 hardening."""

    def __init__(self, root: Any, bounds: ScreenBounds) -> None:
        if tk is None:
            raise RuntimeError("Tk is unavailable in this Python installation")
        self.root = root
        self.bounds = bounds
        self.errors: list[str] = []
        self.hwnd: int | None = None
        self.transparent_ok = False
        self.alive = True
        self.font_family = _choose_font_family(root)
        self.capture_exclusion = CaptureExclusionReport("pending")

        self.tk = tk.Toplevel(root)
        self.tk.withdraw()
        self.tk.overrideredirect(True)
        self.tk.title("Freefall Overlay")
        self.tk.configure(bg=TRANSPARENT_KEY, highlightthickness=0, bd=0)
        try:
            self.tk.wm_attributes("-topmost", True)
        except Exception as exc:
            self.errors.append(f"topmost attribute: {exc}")
        try:
            self.tk.wm_attributes("-transparentcolor", TRANSPARENT_KEY)
            self.transparent_ok = True
        except Exception as exc:
            self.errors.append(f"transparentcolor: {exc}")
        self.tk.geometry(f"{bounds.width}x{bounds.height}+0+0")
        self.canvas = tk.Canvas(
            self.tk,
            width=bounds.width,
            height=bounds.height,
            bg=TRANSPARENT_KEY,
            highlightthickness=0,
            bd=0,
            relief="flat",
            takefocus=0,
        )
        self.canvas.pack(fill="both", expand=True)
        try:
            self.tk.update_idletasks()
        except Exception as exc:
            self.errors.append(f"initial layout: {exc}")

        if sys.platform == "win32":
            try:
                self._setup_windows()
            except Exception as exc:
                self.errors.append(f"Win32 setup: {type(exc).__name__}: {exc}")
                self.capture_exclusion = CaptureExclusionReport(
                    "unsupported",
                    error=f"Win32 overlay setup failed: {exc}",
                )
        else:
            self.capture_exclusion = CaptureExclusionReport(
                "unsupported_platform",
                error="SetWindowDisplayAffinity requires Windows",
            )
            if self.transparent_ok:
                try:
                    self.tk.wm_attributes("-alpha", 0.94)
                    self.tk.deiconify()
                except Exception as exc:
                    self.errors.append(f"show: {exc}")
            else:
                self.errors.append(
                    "overlay hidden because Tk transparentcolor is unavailable"
                )

    def _setup_windows(self) -> None:
        api = _win32_api()
        try:
            child = int(self.tk.winfo_id())
            self.hwnd = api.parent_hwnd(child) or child
        except Exception as exc:
            self.errors.append(f"window handle: {exc}")
            self.capture_exclusion = CaptureExclusionReport(
                "no_window", error="overlay window handle is unavailable"
            )
            return

        try:
            old_style = api.get_exstyle(self.hwnd)
            desired_style = (old_style | OVERLAY_EXSTYLE) & ~WS_EX_APPWINDOW
            ok, error = api.set_exstyle(self.hwnd, desired_style)
            current_style = api.get_exstyle(self.hwnd)
        except Exception as exc:
            self.errors.append(f"extended window styles: {exc}")
            self.capture_exclusion = _enable_capture_exclusion(self.hwnd)
            return
        missing = OVERLAY_EXSTYLE & ~current_style
        if not ok or missing:
            detail = f"SetWindowLongPtrW failed (Windows error {error})" if not ok else (
                f"missing extended styles 0x{missing:x}"
            )
            self.errors.append(detail)
            # Keep an interactive window hidden if it could not be made
            # click-through and no-activate.
            self.capture_exclusion = _enable_capture_exclusion(self.hwnd)
            return

        if not self.transparent_ok:
            # Showing an opaque magic-key canvas over the entire desktop would
            # obscure the user's screen. Keep the window withdrawn and report it.
            self.errors.append("overlay hidden because Tk transparentcolor is unavailable")
            self.capture_exclusion = _enable_capture_exclusion(self.hwnd)
            return

        # NOACTIVATE is already on the wrapper before deiconify, so Tk can
        # mark the window mapped and repaint its canvas without stealing focus.
        try:
            self.tk.deiconify()
            self.tk.update_idletasks()
        except Exception as exc:
            self.errors.append(f"show: {exc}")
            self.capture_exclusion = _enable_capture_exclusion(self.hwnd)
            return

        try:
            positioned, pos_error = api.set_topmost_bounds(self.hwnd, self.bounds)
            if not positioned:
                self.errors.append(
                    f"SetWindowPos failed (Windows error {pos_error})"
                )
        except Exception as exc:
            self.errors.append(f"SetWindowPos: {exc}")

        report = _enable_capture_exclusion(self.hwnd)
        self.capture_exclusion = report
        if report.error:
            self.errors.append(f"capture exclusion {report.status}: {report.error}")

    def destroy(self) -> None:
        if not self.alive:
            return
        self.alive = False
        widget = self.tk
        self.tk = None  # type: ignore[assignment]
        self.canvas = None  # type: ignore[assignment]
        if widget is not None:
            try:
                widget.destroy()
            except Exception:
                pass


def _flight_position(flight: _Flight, t: float) -> tuple[float, float]:
    u = (t - flight.start) / max(1e-6, flight.duration)
    u = min(1.0, max(0.0, u))
    ease = u * u * (3.0 - 2.0 * u)
    x = flight.x0 + (flight.x1 - flight.x0) * ease
    y = flight.y0 + (flight.y1 - flight.y0) * ease - flight.lift * 4.0 * u * (1.0 - u)
    return x, y


class _OverlayPainter:
    """All canvas drawing and text measurement; called only on the root thread."""

    def __init__(self, overlay: "CompanionOverlay") -> None:
        self.overlay = overlay
        self._measure_cache: dict[tuple[Any, ...], tuple[int, int]] = {}

    @property
    def canvas(self) -> Any:
        return self.overlay._window.canvas

    def _font(self, role: str, scale: float) -> tuple[Any, ...]:
        family = getattr(self.overlay._window, "font_family", "Segoe UI")
        sizes = {
            "label": (12, "bold"),
            "detail": (11, ""),
            "bubble": (13, ""),
            "point": (13, "bold"),
            "ink": (13, "bold"),
            "glyph": (11, "bold"),
        }
        dip, weight = sizes[role]
        px = max(8, int(round(dip * scale)))
        if weight:
            return (family, -px, weight)
        return (family, -px)

    def _measure(
        self,
        text: str,
        font: tuple[Any, ...],
        max_width: int | None = None,
    ) -> tuple[int, int]:
        key = (text, font, max_width)
        cached = self._measure_cache.get(key)
        if cached is not None:
            return cached
        canvas = self.canvas
        options: dict[str, Any] = {
            "text": text,
            "font": font,
            "anchor": "nw",
            "fill": TRANSPARENT_KEY,
        }
        if max_width is not None:
            options["width"] = max_width
        try:
            item = canvas.create_text(-10000, -10000, **options)
            bbox = canvas.bbox(item)
            canvas.delete(item)
            if bbox:
                width = int(math.ceil(bbox[2] - bbox[0]))
                height = int(math.ceil(bbox[3] - bbox[1]))
            else:
                width = max(1, len(text)) * 8
                height = 18
        except Exception:
            width = max(1, len(text)) * 8
            height = 18
        if len(self._measure_cache) > 512:
            self._measure_cache.clear()
        self._measure_cache[key] = (width, height)
        return width, height

    def _ellipsize(
        self,
        text: str,
        font: tuple[Any, ...],
        max_width: int,
    ) -> str:
        if max_width <= 0:
            return ""
        if not text:
            return ""
        if self._measure(text, font)[0] <= max_width:
            return text
        ellipsis = "…"
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            candidate = text[:middle].rstrip() + ellipsis
            if self._measure(candidate, font)[0] <= max_width:
                low = middle
            else:
                high = middle - 1
        return text[:low].rstrip() + ellipsis

    def render(self, now: float) -> None:
        canvas = self.canvas
        if canvas is None:
            return
        canvas.delete("all")
        self._render_inks(now)
        self._render_point_beacon_and_trail(now)
        self._render_ripple(now)
        buddy_center = self._render_companion(now)
        self._render_point_label(now)
        self._render_speech_bubble(now, buddy_center)
        self._render_status_pill(now, buddy_center)

    # ----- ink ---------------------------------------------------------

    def _render_inks(self, now: float) -> None:
        for ink in self.overlay._inks:
            if now >= ink.expires:
                continue
            scale = self.overlay._ui_scale_at(self._ink_anchor(ink.geometry))
            self._draw_ink(ink, scale)

    @staticmethod
    def _ink_anchor(geometry: Mapping[str, Any]) -> tuple[float, float]:
        if "x1" in geometry:
            return (geometry["x1"] + geometry.get("x2", geometry["x1"])) / 2.0, (
                geometry["y1"] + geometry.get("y2", geometry["y1"])
            ) / 2.0
        x = float(geometry.get("x", 0.0))
        y = float(geometry.get("y", 0.0))
        if "r" in geometry:
            return x, y
        return x + float(geometry.get("w", 0.0)) / 2.0, y + float(geometry.get("h", 0.0)) / 2.0

    def _draw_ink(self, ink: _Ink, scale: float) -> None:
        canvas = self.canvas
        bounds = self.overlay.bounds
        color = ink.color
        shape = ink.shape
        geom = ink.geometry
        tags = ("ink", f"ink-{shape}")

        if shape == "circle":
            if "r" in geom:
                cx, cy = bounds.to_local(geom["x"], geom["y"])
                radius = float(geom["r"])
                x1, y1, x2, y2 = cx - radius, cy - radius, cx + radius, cy + radius
            else:
                x1, y1, x2, y2 = _flatten_rect(
                    *bounds.to_local(geom["x"], geom["y"]),
                    float(geom["w"]),
                    float(geom["h"]),
                )
            canvas.create_oval(
                x1,
                y1,
                x2,
                y2,
                outline=color,
                width=max(2.0, 3.0 * scale),
                tags=tags,
            )
            return

        if shape in ("rect", "highlight"):
            x1, y1, x2, y2 = _flatten_rect(
                *bounds.to_local(geom["x"], geom["y"]),
                float(geom["w"]),
                float(geom["h"]),
            )
            radius = max(3.0, 6.0 * scale)
            points = _rounded_rect_points(
                x1 - (2.0 * scale if shape == "highlight" else 0.0),
                y1 - (2.0 * scale if shape == "highlight" else 0.0),
                x2 + (2.0 * scale if shape == "highlight" else 0.0),
                y2 + (2.0 * scale if shape == "highlight" else 0.0),
                radius,
            )
            if shape == "highlight":
                canvas.create_polygon(
                    *points,
                    fill=color,
                    stipple="gray25",
                    outline=color,
                    width=max(2.0, 2.5 * scale),
                    joinstyle="round",
                    tags=tags,
                )
            else:
                canvas.create_polygon(
                    *points,
                    fill="",
                    outline=color,
                    width=max(2.0, 2.0 * scale),
                    dash=(max(3, int(round(6 * scale))), max(2, int(round(4 * scale)))),
                    joinstyle="round",
                    tags=tags,
                )
            return

        if shape in ("arrow", "line"):
            ax, ay = bounds.to_local(geom["x1"], geom["y1"])
            bx, by = bounds.to_local(geom["x2"], geom["y2"])
            if abs(bx - ax) < 0.5 and abs(by - ay) < 0.5:
                return
            width = max(2.0, 3.0 * scale)
            if shape == "line":
                canvas.create_line(
                    ax,
                    ay,
                    bx,
                    by,
                    fill=color,
                    width=width,
                    capstyle="round",
                    tags=tags,
                )
                return
            angle = math.atan2(by - ay, bx - ax)
            length = math.hypot(bx - ax, by - ay)
            head = min(14.0 * scale, length * 0.8)
            shaft_x = bx - math.cos(angle) * head * 0.6
            shaft_y = by - math.sin(angle) * head * 0.6
            canvas.create_line(
                ax,
                ay,
                shaft_x,
                shaft_y,
                fill=color,
                width=width,
                capstyle="round",
                tags=tags,
            )
            left_x = bx - math.cos(angle - math.pi / 7.0) * head
            left_y = by - math.sin(angle - math.pi / 7.0) * head
            right_x = bx - math.cos(angle + math.pi / 7.0) * head
            right_y = by - math.sin(angle + math.pi / 7.0) * head
            canvas.create_polygon(
                bx,
                by,
                left_x,
                left_y,
                right_x,
                right_y,
                fill=color,
                outline=color,
                width=1,
                tags=tags,
            )
            return

        if shape in ("text", "label"):
            self._draw_ink_text(ink, scale, tags)

    def _draw_ink_text(self, ink: _Ink, scale: float, tags: tuple[str, ...]) -> None:
        geom = ink.geometry
        bounds = self.overlay.bounds
        canvas = self.canvas
        text = str(geom.get("text", "")).strip()
        if not text:
            return
        if len(text) > 320:
            text = text[:319].rstrip() + "…"
        font = self._font("ink", scale)
        max_text_width = max(120, int(round(260 * scale)))
        gx, gy = float(geom["x"]), float(geom["y"])
        gw = float(geom.get("w", 0.0))
        gh = float(geom.get("h", 0.0))

        if ink.shape == "text":
            if gw > 0 and gh > 0:
                gx += gw / 2.0
                gy += gh / 2.0
                max_text_width = max(100, int(round(min(340 * scale, gw))))
            lx, ly = bounds.to_local(gx, gy)
            text_w, text_h = self._measure(text, font, max_text_width)
            pad_x = 12.0 * scale
            pad_y = 8.0 * scale
            box_w = max(48.0 * scale, text_w + pad_x * 2.0)
            box_h = text_h + pad_y * 2.0
            x1 = lx - box_w / 2.0
            y1 = ly - box_h / 2.0
            x1 = min(max(6.0 * scale, lx - box_w / 2.0), bounds.width - box_w - 6.0 * scale)
            y1 = min(max(6.0 * scale, ly - box_h / 2.0), bounds.height - box_h - 6.0 * scale)
            points = _rounded_rect_points(
                x1, y1, x1 + box_w, y1 + box_h, min(12.0 * scale, box_h / 2.0)
            )
            canvas.create_polygon(
                *points,
                fill=SURFACE,
                outline=ink.color,
                width=max(1.0, 1.5 * scale),
                joinstyle="round",
                tags=tags,
            )
            canvas.create_text(
                x1 + box_w / 2.0,
                y1 + box_h / 2.0,
                text=text,
                font=font,
                fill=WHITE,
                anchor="center",
                justify="center",
                width=max_text_width,
                tags=tags,
            )
            return

        # label: a coloured capsule near the target rect, like the macOS guide
        text_w, text_h = self._measure(text, font, max_text_width)
        pad_x = 11.0 * scale
        pad_y = 7.0 * scale
        box_w = max(36.0 * scale, text_w + pad_x * 2.0)
        box_h = text_h + pad_y * 2.0
        rx1, ry1, rx2, ry2 = _flatten_rect(gx, gy, gw, gh)
        anchor_x = (rx1 + rx2) / 2.0
        below_y = ry2 + 9.0 * scale
        above_y = ry1 - 9.0 * scale - box_h
        global_top = below_y if below_y + box_h <= bounds.bottom - 6.0 * scale else above_y
        global_left = anchor_x - box_w / 2.0
        global_left = max(bounds.left + 6.0 * scale, min(global_left, bounds.right - box_w - 6.0 * scale))
        global_top = max(bounds.top + 6.0 * scale, min(global_top, bounds.bottom - box_h - 6.0 * scale))
        x1, y1 = bounds.to_local(global_left, global_top)
        points = _rounded_rect_points(
            x1, y1, x1 + box_w, y1 + box_h, min(12.0 * scale, box_h / 2.0)
        )
        canvas.create_polygon(
            *points,
            fill=ink.color,
            outline=ink.color,
            width=1,
            joinstyle="round",
            tags=tags,
        )
        canvas.create_text(
            x1 + box_w / 2.0,
            y1 + box_h / 2.0,
            text=text,
            font=font,
            fill=_contrast_text(ink.color),
            anchor="center",
            justify="center",
            width=max_text_width,
            tags=tags,
        )

    # ----- guide target, trail, ripple --------------------------------

    def _render_point_beacon_and_trail(self, now: float) -> None:
        overlay = self.overlay
        bounds = overlay.bounds
        canvas = self.canvas
        target = overlay._point_target
        active = target is not None and (
            overlay._flight is not None
            or (overlay._hold_until is not None and now < overlay._hold_until)
        )
        if active and target is not None:
            scale = overlay._ui_scale_at(target)
            tx, ty = bounds.to_local(target[0], target[1])
            canvas.create_oval(
                tx - 10.0 * scale,
                ty - 10.0 * scale,
                tx + 10.0 * scale,
                ty + 10.0 * scale,
                outline=CANOPY,
                width=max(1.5, 2.2 * scale),
                tags=("point-beacon",),
            )
            phase = ((now - overlay._point_label_created) % 1.15) / 1.15
            outer = (12.0 + 14.0 * phase) * scale
            canvas.create_oval(
                tx - outer,
                ty - outer,
                tx + outer,
                ty + outer,
                outline=CANOPY_HI,
                width=max(1.0, 1.5 * scale),
                tags=("point-beacon", "point-beacon-pulse"),
            )

        flight = overlay._flight
        if flight is not None:
            scale = overlay._ui_scale_at((flight.x1, flight.y1))
            for index in range(12):
                sample_time = now - index * 0.022
                if sample_time < flight.start:
                    break
                x, y = _flight_position(flight, sample_time)
                lx, ly = bounds.to_local(x, y)
                radius = max(0.8, (4.2 - index * 0.27) * scale)
                canvas.create_oval(
                    lx - radius,
                    ly - radius,
                    lx + radius,
                    ly + radius,
                    fill=CANOPY_HI,
                    outline="",
                    tags=("trail",),
                )

    def _render_ripple(self, now: float) -> None:
        overlay = self.overlay
        start = overlay._ripple_start
        if start is None:
            return
        elapsed = now - start
        if elapsed < 0.0 or elapsed >= 0.6:
            return
        target = overlay._point_target
        if target is None:
            return
        scale = overlay._ui_scale_at(target)
        lx, ly = overlay.bounds.to_local(target[0], target[1])
        progress = elapsed / 0.6
        radius = (13.0 + 26.0 * progress) * scale
        self.canvas.create_oval(
            lx - radius,
            ly - radius,
            lx + radius,
            ly + radius,
            outline=CANOPY,
            width=max(1.5, 2.0 * scale),
            tags=("ripple",),
        )

    # ----- companion ---------------------------------------------------

    def _render_companion(self, now: float) -> tuple[float, float]:
        overlay = self.overlay
        canvas = self.canvas
        bounds = overlay.bounds
        state = overlay._state
        body, highlight, deep, accent, effect = _PALETTE[state]
        base_x, base_y = overlay._tip
        scale = overlay._ui_scale_at((base_x, base_y))

        elapsed_state = max(0.0, now - overlay._state_since)
        shake = 0.0
        if state == "error" and elapsed_state < 0.4:
            shake = 6.0 * scale * math.sin((elapsed_state / 0.4) * 3.0 * 2.0 * math.pi) * (
                1.0 - elapsed_state / 0.4
            )
        tip_x, tip_y = bounds.to_local(base_x, base_y)
        tip_x += shake

        breath = 0.0
        if overlay._flight is None and elapsed_state > 2.0 and state not in ("paused", "error"):
            breath = (1.0 - math.cos(2.0 * math.pi * (elapsed_state - 2.0) / 3.6)) / 2.0
        factor = 1.0 + 0.035 * breath
        offset_y = -1.5 * scale * breath
        center_x = tip_x + 13.0 * scale
        center_y = tip_y + 13.0 * scale + offset_y

        # State halo/effects behind the body.
        if state == "listening":
            for phase_offset in (0.0, 0.5):
                phase = ((now - overlay._state_since) / 1.25 + phase_offset) % 1.0
                radius = (12.0 + 11.0 * phase) * scale
                canvas.create_oval(
                    center_x - radius,
                    center_y - radius,
                    center_x + radius,
                    center_y + radius,
                    outline=SKY,
                    width=max(1.2, 1.8 * scale),
                    tags=("companion", "state-listening", "effect-listening"),
                )
        elif state == "working":
            radius = 15.0 * scale
            canvas.create_oval(
                center_x - 12.0 * scale,
                center_y - 12.0 * scale,
                center_x + 12.0 * scale,
                center_y + 12.0 * scale,
                outline="#ffd5c5",
                width=max(1.0, 1.4 * scale),
                tags=("companion", "state-working", "effect-working"),
            )
            start = (now * 300.0) % 360.0
            canvas.create_arc(
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
                start=start,
                extent=115,
                style="arc",
                outline=highlight,
                width=max(2.0, 2.6 * scale),
                tags=("companion", "state-working", "effect-working"),
            )
        elif state == "paused":
            radius = 14.0 * scale
            canvas.create_oval(
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
                outline=HOLD_HI,
                width=max(1.2, 1.8 * scale),
                tags=("companion", "state-paused", "effect-paused"),
            )
        elif state == "error" and elapsed_state < 0.4:
            radius = 14.0 * scale
            canvas.create_oval(
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
                outline=CUTAWAY_HI,
                width=max(1.5, 2.2 * scale),
                tags=("companion", "state-error", "effect-error"),
            )
        elif state == "done" and elapsed_state < 0.7:
            progress = elapsed_state / 0.7
            radius = (11.0 + 18.0 * progress) * scale
            canvas.create_oval(
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
                outline=LANDED,
                width=max(1.5, 2.2 * scale),
                tags=("companion", "state-done", "effect-done"),
            )
        elif state == "idle":
            radius = 13.5 * scale
            canvas.create_oval(
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
                outline="#ffd8ca",
                width=max(1.0, 1.1 * scale),
                tags=("companion", "state-idle", "effect-idle"),
            )

        points = _drop_polygon_points(
            tip_x, tip_y, scale, factor=factor, offset_y=offset_y
        )
        canvas.create_polygon(
            *points,
            fill=body,
            outline=WHITE,
            width=max(1.2, 1.6 * scale),
            joinstyle="round",
            tags=("companion", f"state-{state}", "body"),
        )
        # Inner rim and specular highlight give the flat canvas shape depth.
        rim_radius = 9.0 * scale * factor
        canvas.create_arc(
            center_x - rim_radius,
            center_y - rim_radius,
            center_x + rim_radius,
            center_y + rim_radius,
            start=198,
            extent=96,
            style="arc",
            outline=deep,
            width=max(1.2, 1.8 * scale),
            tags=("companion", f"state-{state}", "body-rim"),
        )
        canvas.create_oval(
            center_x - 6.4 * scale,
            center_y - 5.4 * scale,
            center_x + 1.4 * scale,
            center_y + 0.4 * scale,
            fill=WHITE,
            stipple="gray50",
            outline="",
            tags=("companion", f"state-{state}", "body-shine"),
        )

        if state == "thinking":
            radius = 6.2 * scale
            start = (-now * 330.0) % 360.0
            canvas.create_arc(
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
                start=start,
                extent=190,
                style="arc",
                outline="#d7e8ff",
                width=max(1.6, 2.2 * scale),
                tags=("companion", "state-thinking", "effect-thinking"),
            )
        elif state == "paused":
            bar_w = 2.6 * scale
            bar_h = 8.2 * scale
            gap = 1.8 * scale
            for bar_x in (center_x - gap / 2.0 - bar_w, center_x + gap / 2.0):
                canvas.create_polygon(
                    *_rounded_rect_points(
                        bar_x,
                        center_y - bar_h / 2.0,
                        bar_x + bar_w,
                        center_y + bar_h / 2.0,
                        0.9 * scale,
                        steps=2,
                    ),
                    fill=WHITE,
                    outline="",
                    tags=("companion", "state-paused", "glyph"),
                )
        elif state == "error":
            canvas.create_text(
                center_x,
                center_y - 0.5 * scale,
                text="!",
                font=self._font("glyph", scale),
                fill=WHITE,
                anchor="center",
                tags=("companion", "state-error", "glyph"),
            )
        elif state == "done":
            line_w = max(1.8, 2.4 * scale)
            canvas.create_line(
                center_x - 4.0 * scale,
                center_y + 0.2 * scale,
                center_x - 1.1 * scale,
                center_y + 3.2 * scale,
                center_x + 4.4 * scale,
                center_y - 3.0 * scale,
                fill=WHITE,
                width=line_w,
                capstyle="round",
                joinstyle="round",
                tags=("companion", "state-done", "glyph"),
            )

        return (center_x + bounds.left, center_y + bounds.top)

    # ----- guide label, speech bubble, status pill ---------------------

    def _render_point_label(self, now: float) -> None:
        overlay = self.overlay
        target = overlay._point_target
        text = overlay._point_label.strip()
        if target is None or not text:
            return
        if overlay._flight is None and (
            overlay._hold_until is None or now >= overlay._hold_until
        ):
            return
        if len(text) > 180:
            text = text[:179].rstrip() + "…"
        scale = overlay._ui_scale_at(target)
        bounds = overlay.bounds
        font = self._font("point", scale)
        max_text_w = max(130, int(round(230 * scale)))
        text_w, text_h = self._measure(text, font, max_text_w)
        pad_x, pad_y = 11.0 * scale, 7.0 * scale
        box_w = max(40.0 * scale, text_w + pad_x * 2.0)
        box_h = text_h + pad_y * 2.0
        gx, gy = target
        below_y = gy + 34.0 * scale
        above_y = gy - 34.0 * scale - box_h
        top_global = below_y if below_y + box_h <= bounds.bottom - 6.0 * scale else above_y
        left_global = gx - box_w / 2.0
        left_global = max(
            bounds.left + 6.0 * scale,
            min(left_global, bounds.right - box_w - 6.0 * scale),
        )
        top_global = max(
            bounds.top + 6.0 * scale,
            min(top_global, bounds.bottom - box_h - 6.0 * scale),
        )
        x1, y1 = bounds.to_local(left_global, top_global)
        points = _rounded_rect_points(
            x1, y1, x1 + box_w, y1 + box_h, min(12.0 * scale, box_h / 2.0)
        )
        self.canvas.create_polygon(
            *points,
            fill="#d9481c",
            outline=WHITE,
            width=max(1.0, 1.2 * scale),
            joinstyle="round",
            tags=("point-label",),
        )
        self.canvas.create_text(
            x1 + box_w / 2.0,
            y1 + box_h / 2.0,
            text=text,
            font=font,
            fill=WHITE,
            anchor="center",
            justify="center",
            width=max_text_w,
            tags=("point-label",),
        )

    def _visible_bubble_text(self, bubble: _Bubble, now: float) -> str:
        count = len(bubble.text)
        if count == 0:
            return ""
        per_char = min(0.022, 0.9 / max(1, count))
        visible = int(max(0.0, now - bubble.start) / per_char) + 1
        return bubble.text[: max(1, min(count, visible))]

    def _render_speech_bubble(
        self, now: float, buddy_center: tuple[float, float]
    ) -> None:
        bubble = self.overlay._bubble
        if bubble is None or now >= bubble.expires:
            return
        text = self._visible_bubble_text(bubble, now)
        if not text:
            return
        bounds = self.overlay.bounds
        scale = self.overlay._ui_scale_at(buddy_center)
        font = self._font("bubble", scale)
        max_text_w = max(150, int(round(232 * scale)))
        text_w, text_h = self._measure(text, font, max_text_w)
        pad_x, pad_y, tail = 12.0 * scale, 8.0 * scale, 8.0 * scale
        box_w = max(72.0 * scale, text_w + pad_x * 2.0)
        box_h = text_h + pad_y * 2.0 + 2.0 * scale
        cx, cy = buddy_center
        gap_radius = 25.0 * scale
        right_left = cx + gap_radius
        left_left = cx - gap_radius - box_w
        if right_left + box_w <= bounds.right - 6.0 * scale:
            left = right_left
            tail_on_left = True
        elif left_left >= bounds.left + 6.0 * scale:
            left = left_left
            tail_on_left = False
        else:
            left = min(
                max(bounds.left + 6.0 * scale, cx - box_w / 2.0),
                bounds.right - box_w - 6.0 * scale,
            )
            tail_on_left = cx <= left + box_w / 2.0
        top = cy - box_h / 2.0
        left = max(
            bounds.left + 6.0 * scale,
            min(left, bounds.right - box_w - 6.0 * scale),
        )
        top = max(
            bounds.top + 6.0 * scale,
            min(top, bounds.bottom - box_h - 6.0 * scale),
        )
        x1, y1 = bounds.to_local(left, top)
        x2, y2 = x1 + box_w, y1 + box_h
        tail_y = min(max(cy - bounds.top, y1 + 14.0 * scale), y2 - 14.0 * scale)

        # Tail first, then capsule on top so the join has no seam.
        if tail_on_left:
            tail_points = [x1 + 1.0 * scale, tail_y - 6.0 * scale, x1 - tail, tail_y, x1 + 1.0 * scale, tail_y + 6.0 * scale]
        else:
            tail_points = [x2 - 1.0 * scale, tail_y - 6.0 * scale, x2 + tail, tail_y, x2 - 1.0 * scale, tail_y + 6.0 * scale]
        self.canvas.create_polygon(
            *tail_points,
            fill=SURFACE,
            outline=SURFACE_BORDER,
            width=max(1.0, scale),
            joinstyle="round",
            tags=("bubble", "bubble-tail"),
        )
        points = _rounded_rect_points(
            x1, y1, x2, y2, min(14.0 * scale, box_h / 2.0)
        )
        self.canvas.create_polygon(
            *points,
            fill=SURFACE,
            outline=SURFACE_BORDER,
            width=max(1.0, scale),
            joinstyle="round",
            tags=("bubble",),
        )
        self.canvas.create_text(
            x1 + pad_x,
            y1 + pad_y + 1.0 * scale,
            text=text,
            font=font,
            fill=TEXT,
            anchor="nw",
            justify="left",
            width=max_text_w,
            tags=("bubble", "bubble-text"),
        )

    def _show_status_pill(self) -> bool:
        overlay = self.overlay
        if overlay._state != "idle":
            return True
        if overlay._detail:
            return True
        return bool(overlay._label and overlay._label.lower() != "idle")

    def _render_status_pill(
        self, now: float, buddy_center: tuple[float, float]
    ) -> None:
        overlay = self.overlay
        bounds = overlay.bounds
        if not self._show_status_pill():
            overlay._pill_rect = None
            return
        state = overlay._state
        scale = overlay._ui_scale_at(buddy_center)
        _body, _hi, _deep, accent, _effect = _PALETTE[state]
        caption_font = self._font("label", scale)
        detail_font = self._font("detail", scale)
        caption = overlay._label or state.capitalize()
        detail = overlay._detail
        max_line_w = max(150, int(round(240 * scale)))
        caption = self._ellipsize(caption, caption_font, max_line_w)
        if detail:
            detail = self._ellipsize(detail, detail_font, max_line_w)
        cap_w, cap_h = self._measure(caption, caption_font)
        if detail:
            det_w, det_h = self._measure(detail, detail_font)
            content_w = max(cap_w, det_w)
            content_h = cap_h + 3.0 * scale + det_h
        else:
            content_w = cap_w
            content_h = cap_h
        pad_x = 12.0 * scale
        pad_y = 6.5 * scale
        dot_d = 7.0 * scale
        gap = 7.0 * scale
        box_w = max(60.0 * scale, pad_x + dot_d + gap + content_w + pad_x)
        box_h = max(27.0 * scale, content_h + pad_y * 2.0)

        cx, cy = buddy_center
        desired_left = cx - box_w / 2.0
        desired_top = cy + 19.0 * scale
        if desired_top + box_h > bounds.bottom - 6.0 * scale:
            desired_top = cy - 14.0 * scale - box_h
        left = max(
            bounds.left + 6.0 * scale,
            min(desired_left, bounds.right - box_w - 6.0 * scale),
        )
        top = max(
            bounds.top + 6.0 * scale,
            min(desired_top, bounds.bottom - box_h - 6.0 * scale),
        )
        overlay._pill_rect = (left, top, left + box_w, top + box_h)
        x1, y1 = bounds.to_local(left, top)
        x2, y2 = x1 + box_w, y1 + box_h
        points = _rounded_rect_points(
            x1, y1, x2, y2, min(box_h / 2.0, 18.0 * scale)
        )
        self.canvas.create_polygon(
            *points,
            fill=SURFACE,
            outline=SURFACE_BORDER,
            width=max(1.0, scale),
            joinstyle="round",
            tags=("pill", f"pill-{state}"),
        )
        dot_radius = dot_d / 2.0
        if state == "listening":
            pulse = 0.5 + 0.5 * math.sin((now - overlay._state_since) * 2.0 * math.pi / 1.2)
            dot_radius = (2.7 + 1.2 * pulse) * scale
        dot_x = x1 + pad_x + dot_d / 2.0
        dot_y = y1 + pad_y + cap_h / 2.0
        self.canvas.create_oval(
            dot_x - dot_radius,
            dot_y - dot_radius,
            dot_x + dot_radius,
            dot_y + dot_radius,
            fill=accent,
            outline="",
            tags=("pill", f"pill-{state}", "pill-dot"),
        )
        text_x = x1 + pad_x + dot_d + gap
        if detail:
            caption_y = y1 + pad_y
            self.canvas.create_text(
                text_x,
                caption_y,
                text=caption,
                font=caption_font,
                fill=TEXT,
                anchor="nw",
                tags=("pill", f"pill-{state}", "pill-caption"),
            )
            self.canvas.create_text(
                text_x,
                caption_y + cap_h + 3.0 * scale,
                text=detail,
                font=detail_font,
                fill=TEXT_MUTED,
                anchor="nw",
                tags=("pill", f"pill-{state}", "pill-detail"),
            )
        else:
            self.canvas.create_text(
                text_x,
                (y1 + y2) / 2.0,
                text=caption,
                font=caption_font,
                fill=TEXT,
                anchor="w",
                tags=("pill", f"pill-{state}", "pill-caption"),
            )


class CompanionOverlay:
    """Windows companion overlay with Guide flight, ink, bubbles and states.

    All public methods may be called from any thread.  Calls made on the Tk
    root thread update and repaint immediately; calls from other threads are
    queued and applied by the root thread's ``after`` loop, so no Tk call ever
    happens off the root thread.

    Capture exclusion is observable through ``capture_exclusion``,
    ``capture_exclusion_status`` and ``capture_exclusion_error`` (plus
    ``diagnostics()``).  Unsupported or failed privacy hardening is therefore
    reported rather than hidden.
    """

    def __init__(
        self,
        root: Any,
        *,
        bounds: ScreenBounds | None = None,
        window_factory: Callable[[Any, ScreenBounds], Any] | None = None,
        clock: Callable[[], float] | None = None,
        cursor_provider: Callable[[], tuple[float, float] | None] | None = None,
        scale_provider: Callable[[float, float], float] | None = None,
    ) -> None:
        self.root = root
        self._root_thread = threading.get_ident()
        self._clock = clock if clock is not None else time.monotonic
        self._cursor_provider = cursor_provider
        self._scale_provider = scale_provider
        self._commands: queue.Queue[Callable[[], None]] = queue.Queue()
        self._errors: list[str] = []
        self._tick_id: Any = None
        self._closed = False
        self._last_tick: float | None = None
        self._defer_render = False

        self.dpi_status = "not_windows"
        if sys.platform == "win32":
            try:
                from ._win32 import ensure_dpi_aware

                ensure_dpi_aware()
                self.dpi_status = "per_monitor_v2"
            except Exception as exc:
                self.dpi_status = f"error: {exc}"
                self._errors.append(self.dpi_status)

        self.bounds = bounds if bounds is not None else _virtual_screen_bounds(root)
        factory = window_factory if window_factory is not None else _TkOverlayWindow
        self._window = factory(root, self.bounds)
        self._painter = _OverlayPainter(self)

        self._state = "idle"
        self._label = "Idle"
        self._detail = ""
        self._state_since = self._now()
        self._auto_idle_at: float | None = None

        self._inks: list[_Ink] = []
        self._bubble: _Bubble | None = None
        self._point_target: tuple[float, float] | None = None
        self._point_label = ""
        self._point_label_created = self._now()
        self._hold_until: float | None = None
        self._flight: _Flight | None = None
        self._ripple_start: float | None = None
        self._pill_rect: tuple[float, float, float, float] | None = None

        initial_scale = self._ui_scale_at(
            (self.bounds.left + self.bounds.width / 2.0, self.bounds.top + self.bounds.height / 2.0)
        )
        cursor = self._read_cursor()
        if cursor is not None:
            target_x, target_y = self._follow_position(cursor, initial_scale)
        else:
            target_x = self.bounds.left + self.bounds.width / 2.0 - 13.0 * initial_scale
            target_y = self.bounds.top + self.bounds.height / 2.0 - 13.0 * initial_scale
        self._tip: tuple[float, float] = (target_x, target_y)
        self._velocity: tuple[float, float] = (0.0, 0.0)

        self._render_safely()
        self._schedule_tick()

    # ----- public API --------------------------------------------------

    def status(self, label: str, detail: str = "") -> None:
        """Set the companion state and optional secondary text."""

        if self._closed:
            return
        state, display = normalize_status_text(label)
        clean_detail = "" if detail is None else " ".join(str(detail).split())
        if len(clean_detail) > 180:
            clean_detail = clean_detail[:179].rstrip() + "…"

        def apply() -> None:
            if self._closed:
                return
            now = self._now()
            changed = state != self._state
            self._state = state
            self._label = display
            self._detail = clean_detail
            if changed or state in ("done", "error"):
                self._state_since = now
            if state == "done":
                self._auto_idle_at = now + DONE_HOLD_S
            elif state == "error":
                self._auto_idle_at = now + ERROR_HOLD_S
            else:
                self._auto_idle_at = None
            self._render_safely()

        self._run_on_root(apply)

    def point(self, x: float, y: float, label: str = "") -> None:
        """Fly the companion's tip to global physical pixel ``(x, y)``."""

        if self._closed:
            return
        target_x = _finite_number(x, "x")
        target_y = _finite_number(y, "y")
        clean_label = "" if label is None else str(label).strip()
        if len(clean_label) > 180:
            clean_label = clean_label[:179].rstrip() + "…"

        def apply() -> None:
            if self._closed:
                return
            now = self._now()
            if self._flight is not None:
                start_x, start_y = _flight_position(self._flight, now)
            else:
                start_x, start_y = self._tip
            self._tip = (start_x, start_y)
            distance = math.hypot(target_x - start_x, target_y - start_y)
            if distance < 1.0:
                duration = 0.25
            else:
                duration = min(1.2, max(0.55, distance / 900.0))
            scale = self._ui_scale_at((target_x, target_y))
            lift = min(distance * 0.22, 110.0 * scale)
            self._flight = _Flight(
                start_x, start_y, target_x, target_y, now, duration, lift
            )
            self._point_target = (target_x, target_y)
            self._point_label = clean_label
            self._point_label_created = now
            self._hold_until = None
            self._ripple_start = None
            self._velocity = (0.0, 0.0)
            self._render_safely()

        self._run_on_root(apply)

    def draw(
        self,
        shape: str,
        params: Mapping[str, Any],
        color: str = DEFAULT_INK_COLOR,
        ttl_ms: int | float = 1200,
        region: Any = None,
        frame_size: Any = None,
    ) -> None:
        """Draw ``shape`` with protocol ``ink.draw`` params and a TTL.

        ``region``/``frame_size`` map screenshot pixels to global physical
        pixels before the ink is queued.  ``ttl_ms=0`` removes immediately.
        """

        if self._closed:
            return
        normalized = normalize_draw_shape(shape)
        if normalized == "clear":
            self.clear()
            return
        if not isinstance(params, Mapping):
            raise ValueError("params must be a mapping")
        ttl = _validate_ttl_ms(ttl_ms)
        geometry = map_draw_params(normalized, params, region=region, frame_size=frame_size)
        normalized_color = normalize_color(color)
        if normalized in ("text", "label"):
            text = str(geometry.get("text", ""))
            if len(text) > 360:
                geometry["text"] = text[:359].rstrip() + "…"

        def apply() -> None:
            if self._closed or ttl <= 0:
                return
            now = self._now()
            self._inks.append(
                _Ink(
                    shape=normalized,
                    geometry=geometry,
                    color=normalized_color,
                    ttl_ms=ttl,
                    created=now,
                    expires=now + ttl / 1000.0,
                )
            )
            if len(self._inks) > MAX_INK_ITEMS:
                del self._inks[: len(self._inks) - MAX_INK_ITEMS]
            self._render_safely()

        self._run_on_root(apply)

    def say(self, text: str) -> None:
        """Show a type-on speech bubble beside the companion."""

        if self._closed:
            return
        clean_text = "" if text is None else str(text).strip().replace("\r\n", "\n").replace("\r", "\n")
        if len(clean_text) > 320:
            clean_text = clean_text[:319].rstrip() + "…"

        def apply() -> None:
            if self._closed:
                return
            now = self._now()
            if not clean_text:
                self._bubble = None
                self._render_safely()
                return
            char_count = len(clean_text)
            typed_duration = min(0.9, 0.022 * char_count)
            words = len(clean_text.split())
            expires = now + typed_duration + 3.0 + 0.04 * words + 0.4
            self._bubble = _Bubble(
                text=clean_text,
                start=now,
                expires=expires,
                typed_duration=typed_duration,
            )
            self._render_safely()

        self._run_on_root(apply)

    def clear(self) -> None:
        """Remove ink, Guide target/label and the speech bubble."""

        if self._closed:
            return

        def apply() -> None:
            if self._closed:
                return
            self._clear_on_root()
            self._render_safely()

        self._run_on_root(apply)

    def close(self) -> None:
        """Destroy the overlay window and cancel its root-thread timers."""

        if self._closed:
            return
        if threading.get_ident() != self._root_thread:
            self._commands.put(self._close_on_root)
            return
        self._close_on_root()

    def __enter__(self) -> "CompanionOverlay":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    # ----- observable state -------------------------------------------

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def state(self) -> str:
        return self._state

    @property
    def state_label(self) -> str:
        return self._label

    @property
    def state_detail(self) -> str:
        return self._detail

    @property
    def tip(self) -> tuple[float, float]:
        return self._tip

    @property
    def pill_rect(self) -> tuple[float, float, float, float] | None:
        return self._pill_rect

    @property
    def hwnd(self) -> int | None:
        return getattr(self._window, "hwnd", None)

    @property
    def transparent(self) -> bool:
        return bool(getattr(self._window, "transparent_ok", False))

    @property
    def capture_exclusion(self) -> CaptureExclusionReport:
        report = getattr(self._window, "capture_exclusion", None)
        if isinstance(report, CaptureExclusionReport):
            return report
        if isinstance(report, Mapping):
            return CaptureExclusionReport(
                status=str(report.get("status", "unsupported")),
                affinity=report.get("affinity"),
                error=report.get("error"),
                winerror=report.get("winerror"),
            )
        if isinstance(report, str):
            return CaptureExclusionReport(report)
        return CaptureExclusionReport(
            "unsupported",
            error="overlay window did not report capture exclusion status",
        )

    @property
    def capture_exclusion_status(self) -> str:
        return self.capture_exclusion.status

    @property
    def capture_exclusion_error(self) -> str | None:
        return self.capture_exclusion.error

    @property
    def privacy_status(self) -> str:
        return self.capture_exclusion_status

    @property
    def window_errors(self) -> tuple[str, ...]:
        return tuple(getattr(self._window, "errors", ()) or ())

    @property
    def errors(self) -> tuple[str, ...]:
        return tuple((*self.window_errors, *self._errors))

    @property
    def ink_count(self) -> int:
        return len(self._inks)

    def diagnostics(self) -> dict[str, Any]:
        report = self.capture_exclusion
        return {
            "state": self._state,
            "label": self._label,
            "detail": self._detail,
            "bounds": self.bounds.as_dict(),
            "hwnd": self.hwnd,
            "dpi_status": self.dpi_status,
            "transparent": self.transparent,
            "capture_exclusion": report.as_dict(),
            "window_errors": list(self.window_errors),
            "errors": list(self._errors),
            "ink_count": len(self._inks),
            "closed": self._closed,
        }

    def status_report(self) -> dict[str, Any]:
        return self.diagnostics()

    # ----- root-thread dispatch and timing ----------------------------

    def _now(self) -> float:
        return float(self._clock())

    def _run_on_root(self, fn: Callable[[], None]) -> None:
        if self._closed:
            return
        if threading.get_ident() == self._root_thread:
            self._invoke(fn)
        else:
            self._commands.put(fn)

    def _invoke(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception as exc:
            self._errors.append(f"{type(exc).__name__}: {exc}")
            if len(self._errors) > 32:
                del self._errors[:-32]

    def _schedule_tick(self) -> None:
        if self._closed or self._tick_id is not None:
            return
        try:
            self._tick_id = self.root.after(TICK_MS, self._after_tick)
        except Exception as exc:
            self._errors.append(f"after: {exc}")
            self._close_on_root()

    def _after_tick(self) -> None:
        self._tick_id = None
        if self._closed:
            return
        self._tick()
        self._schedule_tick()

    def _tick(self) -> None:
        self._defer_render = True
        try:
            while True:
                fn = self._commands.get_nowait()
                self._invoke(fn)
        except queue.Empty:
            pass
        if not self._closed:
            self._invoke(self._advance)
        self._defer_render = False
        if self._closed:
            return
        self._invoke(self._render_safely)

    def _render_safely(self) -> None:
        if self._closed or self._defer_render:
            return
        canvas = getattr(self._window, "canvas", None)
        if canvas is None:
            return
        try:
            self._painter.render(self._now())
        except Exception as exc:
            self._errors.append(f"render: {type(exc).__name__}: {exc}")
            if len(self._errors) > 32:
                del self._errors[:-32]
            if tk is not None and isinstance(exc, tk.TclError):
                self._close_on_root()

    def _advance(self) -> None:
        now = self._now()
        if self._last_tick is None:
            dt = 1.0 / 60.0
        else:
            dt = min(0.05, max(0.0, now - self._last_tick))
        self._last_tick = now

        if self._auto_idle_at is not None and now >= self._auto_idle_at:
            self._state = "idle"
            self._label = "Idle"
            self._detail = ""
            self._state_since = now
            self._auto_idle_at = None

        if self._flight is not None:
            flight = self._flight
            if now >= flight.start + flight.duration:
                self._tip = (flight.x1, flight.y1)
                self._velocity = (0.0, 0.0)
                self._flight = None
                self._ripple_start = now
                self._hold_until = now + GUIDE_HOLD_S
            else:
                self._tip = _flight_position(flight, now)

        if (
            self._flight is None
            and self._hold_until is not None
            and now >= self._hold_until
        ):
            self._hold_until = None
            self._point_target = None
            self._point_label = ""
            self._velocity = (0.0, 0.0)

        if self._ripple_start is not None and now - self._ripple_start >= 0.6:
            self._ripple_start = None
        if self._bubble is not None and now >= self._bubble.expires:
            self._bubble = None
        if self._inks:
            self._inks = [ink for ink in self._inks if now < ink.expires]

        can_follow = (
            self._flight is None
            and self._hold_until is None
            and self._state not in ("working", "paused")
        )
        if can_follow:
            cursor = self._read_cursor()
            if cursor is not None:
                scale = self._ui_scale_at(cursor)
                target_x, target_y = self._follow_position(cursor, scale)
                k = 120.0
                damping = 2.0 * math.sqrt(k) * 0.72
                vx, vy = self._velocity
                ax = k * (target_x - self._tip[0]) - damping * vx
                ay = k * (target_y - self._tip[1]) - damping * vy
                vx += ax * dt
                vy += ay * dt
                nx = self._tip[0] + vx * dt
                ny = self._tip[1] + vy * dt
                nx, ny = self._clamp_tip(nx, ny, scale)
                self._tip = (nx, ny)
                self._velocity = (vx, vy)

    def _clear_on_root(self) -> None:
        self._inks.clear()
        self._bubble = None
        self._point_target = None
        self._point_label = ""
        self._hold_until = None
        self._flight = None
        self._ripple_start = None
        self._velocity = (0.0, 0.0)
        self._pill_rect = None

    def _close_on_root(self) -> None:
        if self._closed:
            return
        self._closed = True
        tick_id = self._tick_id
        self._tick_id = None
        if tick_id is not None:
            try:
                self.root.after_cancel(tick_id)
            except Exception:
                pass
        # Discard queued operations: nothing should touch Tk after destroy.
        while True:
            try:
                self._commands.get_nowait()
            except queue.Empty:
                break
        try:
            self._window.destroy()
        except Exception as exc:
            self._errors.append(f"destroy: {exc}")
        self._inks.clear()
        self._bubble = None
        self._flight = None
        self._point_target = None
        self._point_label = ""

    # ----- pointer, DPI and bounds helpers ----------------------------

    def _read_cursor(self) -> tuple[float, float] | None:
        if self._cursor_provider is not None:
            try:
                value = self._cursor_provider()
                if value is None:
                    return None
                return _finite_number(value[0], "cursor.x"), _finite_number(value[1], "cursor.y")
            except Exception:
                return None
        if sys.platform == "win32":
            try:
                position = _win32_api().cursor_position()
                if position is not None:
                    return position
            except Exception:
                pass
        try:
            px, py = self.root.winfo_pointerxy()
            x, y = _finite_number(px, "cursor.x"), _finite_number(py, "cursor.y")
            if self.bounds.left <= x < self.bounds.right and self.bounds.top <= y < self.bounds.bottom:
                return x, y
        except Exception:
            pass
        return None

    def _ui_scale_at(self, point: tuple[float, float]) -> float:
        if self._scale_provider is not None:
            try:
                return min(4.0, max(1.0, float(self._scale_provider(point[0], point[1]))))
            except Exception:
                return 1.0
        if sys.platform == "win32":
            try:
                scale = _win32_api().dpi_at(point[0], point[1])
                if scale is not None:
                    return scale
            except Exception:
                pass
        return 1.0

    def _follow_position(self, cursor: tuple[float, float], scale: float) -> tuple[float, float]:
        cx, cy = cursor
        offset = 24.0 * scale
        body_width = 28.0 * scale
        x = cx + offset
        if x + body_width > self.bounds.right:
            x = cx - offset - body_width
        y = cy + 20.0 * scale
        if y + body_width > self.bounds.bottom:
            y = cy - 20.0 * scale - body_width
        return self._clamp_tip(x, y, scale)

    def _clamp_tip(self, x: float, y: float, scale: float) -> tuple[float, float]:
        body = 28.0 * scale
        margin = 2.0 * scale
        min_x = self.bounds.left + margin
        max_x = max(min_x, self.bounds.right - body - margin)
        min_y = self.bounds.top + margin
        max_y = max(min_y, self.bounds.bottom - body - margin)
        return min(max(x, min_x), max_x), min(max(y, min_y), max_y)

