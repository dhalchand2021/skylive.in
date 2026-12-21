"""Native Windows capture sessions for Full-screen and Private modes.

Full-screen mode captures the selected physical display with MSS.  When
``exclude_apps`` is supplied, visible windows whose executable basename (or
bound ``Target``) matches exactly are painted black *after* the capture.  That
mask is deliberately best effort: it cannot reconstruct content behind an
excluded window, may over-mask overlapping foreground pixels inside that
window's rectangle, and does not use WGC's per-process exclusion.

Private mode never grabs the desktop.  Each window of the bound
``windows_accessibility.Target`` (pid plus process creation time) is rendered
directly to an off-screen DIB by HWND with
``PrintWindow(PW_RENDERFULLCONTENT)``, checked for content, and composited on a
black canvas at its physical screen position.  Other applications can never
bleed into that canvas because their pixels are never read.  Minimized,
cloaked, invalid, inaccessible, or all-black windows are skipped; when no
usable target window remains, ``frame()`` returns ``None``.  It never falls
back to capturing the display.

PrintWindow can return black for some GPU-composited, protected, or UWP
surfaces.  Those windows fail closed (no frame) rather than leaking desktop
content.  Native Windows.Graphics.Capture is not used here.
"""
from __future__ import annotations

import ctypes
import importlib
import inspect
import io
import ntpath
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from PIL import Image, ImageDraw

from .capture.backends import CaptureError
from .capture.gate import downscale, encode_jpeg

__all__ = [
    "CROP_PADDING",
    "CapturedWindow",
    "CaptureError",
    "CaptureSession",
    "ExcludeWindow",
    "PW_RENDERFULLCONTENT",
]

PW_RENDERFULLCONTENT = 0x00000002
CROP_PADDING = 8
MAX_WINDOW_PIXELS = 100_000_000

_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_DIB_RGB_COLORS = 0
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_UWP_FRAME_CLASS = "ApplicationFrameWindow"
_UWP_CORE_CLASS = "Windows.UI.Core.CoreWindow"
_MISSING = object()

_CREATION_NAMES = (
    "creation",
    "creation_time",
    "process_creation_time",
    "process_start_time",
    "start_time",
    "created",
    "created_at",
    "create_time",
    "creation_filetime",
    "creationFileTime",
    "startTime",
    "processCreationTime",
)


@dataclass(frozen=True)
class CapturedWindow:
    """One window rendered by a capture backend.

    ``bounds`` is ``(left, top, right, bottom)`` in physical virtual-screen
    pixels.  It must describe exactly the pixels in ``image``.
    """

    image: Image.Image
    bounds: tuple[int, int, int, int]
    hwnd: int | None = None


@dataclass(frozen=True)
class ExcludeWindow:
    """A visible top-level window available to the full-screen exclude mask."""

    hwnd: int
    pid: int
    creation: int | None
    executable: str
    left: int
    top: int
    right: int
    bottom: int
    class_name: str = ""

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)


@dataclass(frozen=True)
class _Display:
    id: int
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def region(self) -> list[int]:
        return [self.left, self.top, self.width, self.height]


@dataclass(frozen=True)
class _Binding:
    pid: int | None
    creation: Any | None


@dataclass(frozen=True)
class _WindowView:
    hwnd: int
    left: int
    top: int
    right: int
    bottom: int
    visible: bool
    minimized: bool
    cloaked: bool
    on_screen: bool
    direct_pid: int | None
    direct_creation: Any | None
    owner_pid: int | None
    owner_creation: Any | None
    executable: str
    raw: Any

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)


def _get(obj: Any, names: Sequence[str], default: Any = _MISSING) -> Any:
    if obj is None:
        return None if default is _MISSING else default
    if isinstance(obj, Mapping):
        for name in names:
            if name in obj:
                value = obj[name]
                if value is not None:
                    return value
        return None if default is _MISSING else default
    for name in names:
        if hasattr(obj, name):
            try:
                value = getattr(obj, name)
            except (AttributeError, OSError, RuntimeError, ValueError):
                continue
            if value is not None:
                return value
    return None if default is _MISSING else default


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _as_bool(value: Any, default: bool) -> bool:
    if value is None or value is _MISSING:
        return default
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"false", "0", "no", "off"}:
            return False
        if lowered in {"true", "1", "yes", "on"}:
            return True
    return bool(value)


def _binding_parts(obj: Any) -> _Binding:
    owner = _get(obj, ("owner",), None)
    pid = _as_int(_get(obj, ("pid", "process_id", "processId"), None))
    creation = _get(obj, _CREATION_NAMES, None)
    if pid is None and owner is not None:
        pid = _as_int(_get(owner, ("pid", "process_id", "processId"), None))
    if creation is None and owner is not None:
        creation = _get(owner, _CREATION_NAMES, None)
    if pid is None and isinstance(obj, int) and not isinstance(obj, bool):
        pid = obj
    return _Binding(pid, creation)


def _same_binding(left: _Binding, right: _Binding) -> bool:
    if left.pid is None or right.pid is None or left.pid != right.pid:
        return False
    if left.creation is not None and right.creation is not None:
        return left.creation == right.creation
    return True


def _normalize_bounds_value(value: Any, image_size: tuple[int, int] | None = None) -> tuple[int, int, int, int] | None:
    """Return (left, top, right, bottom) from common rect representations."""

    if value is None:
        return None
    if isinstance(value, Mapping):
        if all(k in value for k in ("left", "top", "right", "bottom")):
            coords = tuple(_as_int(value[k]) for k in ("left", "top", "right", "bottom"))
            if None in coords:
                return None
            return coords  # type: ignore[return-value]
        if all(k in value for k in ("left", "top", "width", "height")):
            x, y, w, h = (_as_int(value[k]) for k in ("left", "top", "width", "height"))
            if None in (x, y, w, h):
                return None
            return (x, y, x + w, y + h)  # type: ignore[operator]
        if all(k in value for k in ("x", "y", "w", "h")):
            x, y, w, h = (_as_int(value[k]) for k in ("x", "y", "w", "h"))
            if None in (x, y, w, h):
                return None
            return (x, y, x + w, y + h)  # type: ignore[operator]
        if all(k in value for k in ("x", "y", "width", "height")):
            x, y, w, h = (_as_int(value[k]) for k in ("x", "y", "width", "height"))
            if None in (x, y, w, h):
                return None
            return (x, y, x + w, y + h)  # type: ignore[operator]
        return None

    if all(hasattr(value, k) for k in ("left", "top", "right", "bottom")):
        coords = tuple(_as_int(getattr(value, k)) for k in ("left", "top", "right", "bottom"))
        if None in coords:
            return None
        return coords  # type: ignore[return-value]
    if all(hasattr(value, k) for k in ("left", "top", "width", "height")):
        x, y, w, h = (_as_int(getattr(value, k)) for k in ("left", "top", "width", "height"))
        if None in (x, y, w, h):
            return None
        return (x, y, x + w, y + h)  # type: ignore[operator]
    if all(hasattr(value, k) for k in ("x", "y", "w", "h")):
        x, y, w, h = (_as_int(getattr(value, k)) for k in ("x", "y", "w", "h"))
        if None in (x, y, w, h):
            return None
        return (x, y, x + w, y + h)  # type: ignore[operator]
    if all(hasattr(value, k) for k in ("x", "y", "width", "height")):
        x, y, w, h = (_as_int(getattr(value, k)) for k in ("x", "y", "width", "height"))
        if None in (x, y, w, h):
            return None
        return (x, y, x + w, y + h)  # type: ignore[operator]

    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)) and len(value) == 4:
        a, b, c, d = (_as_int(v) for v in value)
        if None in (a, b, c, d):
            return None
        xywh = (a, b, a + c, b + d)  # type: ignore[operator]
        ltrb = (a, b, c, d)  # type: ignore[assignment]
        if image_size is not None:
            valid_xywh = c > 0 and d > 0 and (c, d) == image_size
            valid_ltrb = c > a and d > b and (c - a, d - b) == image_size  # type: ignore[operator]
            if valid_xywh and valid_ltrb:
                return ltrb if ltrb == xywh else ltrb  # type: ignore[return-value]
            if valid_ltrb:
                return ltrb  # type: ignore[return-value]
            if valid_xywh:
                return xywh  # type: ignore[return-value]
            return None
        # Core protocol windows use [x, y, width, height].
        if c < 0 or d < 0:  # type: ignore[operator]
            return ltrb  # type: ignore[return-value]
        return xywh  # type: ignore[return-value]
    return None


def _extract_window(rec: Any) -> _WindowView | None:
    if isinstance(rec, int) and not isinstance(rec, bool):
        return None
    info = _get(rec, ("info",), None)
    hwnd = _as_int(_get(rec, ("hwnd", "handle", "window_handle"), None))
    if hwnd is None or hwnd <= 0:
        return None

    rect = None
    for source in (info, rec):
        if source is None:
            continue
        direct = _normalize_bounds_value(source, None)
        if direct is not None:
            rect = direct
            break
        for key in ("rect", "bounds", "frame"):
            candidate = _get(source, (key,), None)
            if candidate is not None:
                rect = _normalize_bounds_value(candidate, None)
                if rect is not None:
                    break
        if rect is not None:
            break
    if rect is None:
        return None
    left, top, right, bottom = rect
    if right <= left or bottom <= top:
        return None

    def pick(names: Sequence[str], default: Any) -> Any:
        value = _get(info, names, _MISSING) if info is not None else _MISSING
        if value is not _MISSING:
            return value
        return _get(rec, names, default)

    owner = pick(("owner",), None)
    owner_binding = _binding_parts(owner) if owner is not None else _Binding(None, None)
    direct_pid = _as_int(pick(("pid", "process_id", "processId"), None))
    direct_creation = pick(_CREATION_NAMES, None)
    if owner_binding.pid is None and direct_pid is None:
        # Some adapters expose the binding as {"owner": Target} on the record.
        record_binding = _binding_parts(rec)
        owner_binding = record_binding

    executable = str(
        _get(info, ("executable", "image_path", "exe", "path"), None)
        or _get(rec, ("executable", "image_path", "exe", "path"), None)
        or ""
    )
    return _WindowView(
        hwnd=hwnd,
        left=left,
        top=top,
        right=right,
        bottom=bottom,
        visible=_as_bool(pick(("visible", "is_visible"), True), True),
        minimized=_as_bool(pick(("minimized", "is_minimized", "iconic"), False), False),
        cloaked=_as_bool(pick(("cloaked", "is_cloaked"), False), False),
        on_screen=_as_bool(pick(("on_screen", "onScreen"), True), True),
        direct_pid=direct_pid,
        direct_creation=direct_creation,
        owner_pid=owner_binding.pid,
        owner_creation=owner_binding.creation,
        executable=executable,
        raw=rec,
    )


def _extract_exclude_window(rec: Any) -> tuple[int, int, Any, str, tuple[int, int, int, int]] | None:
    if isinstance(rec, ExcludeWindow):
        return rec.hwnd, rec.pid, rec.creation, rec.executable, rec.bounds
    view = _extract_window(rec)
    if view is None:
        return None
    pid = view.owner_pid if view.owner_pid is not None else view.direct_pid
    if pid is None:
        return None
    creation = view.owner_creation if view.owner_pid is not None else view.direct_creation
    return view.hwnd, pid, creation, view.executable, view.bounds


def _normalize_display(raw: Any, fallback_id: int = 1) -> _Display:
    display_id = _as_int(_get(raw, ("display_id", "id", "index"), fallback_id))
    if display_id is None:
        display_id = fallback_id
    origin = _get(raw, ("origin", "position"), None)
    left = _get(raw, ("x", "left"), None)
    top = _get(raw, ("y", "top"), None)
    if left is None and isinstance(origin, Sequence) and len(origin) >= 2:
        left = origin[0]
        top = origin[1]
    left_i = _as_int(round(float(left or 0)))
    top_i = _as_int(round(float(top or 0)))
    width = _get(raw, ("width_pt", "width", "w"), None)
    height = _get(raw, ("height_pt", "height", "h"), None)
    if width is None:
        right = _get(raw, ("right",), None)
        if right is not None:
            width = float(right) - float(left or 0)
    if height is None:
        bottom = _get(raw, ("bottom",), None)
        if bottom is not None:
            height = float(bottom) - float(top or 0)
    width_i = _as_int(round(float(width or 0)))
    height_i = _as_int(round(float(height or 0)))
    if left_i is None or top_i is None or width_i is None or height_i is None or width_i <= 0 or height_i <= 0:
        raise CaptureError("invalid display geometry")
    return _Display(display_id, left_i, top_i, left_i + width_i, top_i + height_i)


def _image_has_content(image: Image.Image) -> bool:
    if image.width <= 0 or image.height <= 0:
        return False
    if image.mode != "RGB":
        image = image.convert("RGB")
    return image.getbbox() is not None


def _to_rgb_image(value: Any) -> Image.Image:
    if isinstance(value, Image.Image):
        return value.copy() if value.mode != "RGB" else value
    if isinstance(value, (bytes, bytearray)):
        with Image.open(io.BytesIO(bytes(value))) as opened:
            return opened.convert("RGB")
    if hasattr(value, "bgra") and hasattr(value, "size"):
        return Image.frombytes("RGB", tuple(value.size), value.bgra, "raw", "BGRX")
    raise CaptureError(f"capture backend returned unsupported image type: {type(value).__name__}")


def _call_compatible(fn: Callable[..., Any], calls: Sequence[tuple[Any, ...]]) -> Any:
    try:
        signature = inspect.signature(fn)
    except (TypeError, ValueError):
        return fn(*calls[0])
    for args in calls:
        try:
            signature.bind(*args)
        except TypeError:
            continue
        return fn(*args)
    return fn(*calls[0])


def _interpret_validation(result: Any, target: Any) -> bool:
    if result is None or result is True:
        return True
    if result is False:
        return False
    if isinstance(result, Mapping):
        for key in ("valid", "ok", "alive"):
            if key in result:
                return bool(result[key])
        if "error" in result or "reason" in result:
            return False
        binding = _binding_parts(result)
        return _same_binding(binding, _binding_parts(target)) if binding.pid is not None else bool(result)
    if isinstance(result, tuple) and result and isinstance(result[0], bool):
        if not result[0]:
            return False
        return len(result) == 1 or result[1] in (None, True, "", "ok", "valid")
    for key in ("valid", "ok", "alive"):
        if hasattr(result, key):
            return bool(getattr(result, key))
    if hasattr(result, "error") or hasattr(result, "reason"):
        return False
    binding = _binding_parts(result)
    if binding.pid is not None:
        return _same_binding(binding, _binding_parts(target))
    return bool(result)


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_int32),
        ("top", ctypes.c_int32),
        ("right", ctypes.c_int32),
        ("bottom", ctypes.c_int32),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class _RGBQUAD(ctypes.Structure):
    _fields_ = [
        ("rgbBlue", ctypes.c_uint8),
        ("rgbGreen", ctypes.c_uint8),
        ("rgbRed", ctypes.c_uint8),
        ("rgbReserved", ctypes.c_uint8),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", _RGBQUAD * 1),
    ]


def _last_error() -> int:
    getter = getattr(ctypes, "get_last_error", None)
    return int(getter()) if getter is not None else 0


def _print_window_rgb(
    hwnd: int,
    width: int,
    height: int,
    calls: Any,
    *,
    print_window: Callable[[Any, Any, int], Any] | None = None,
) -> Image.Image | None:
    """Render one HWND into a top-down 32-bit DIB and release all GDI handles."""

    if width <= 0 or height <= 0:
        return None
    gdi = calls.gdi32
    memdc = gdi.CreateCompatibleDC(None)
    if not memdc:
        raise OSError(_last_error() or 1, "CreateCompatibleDC failed")

    bitmap = None
    old_bitmap = None
    try:
        info = _BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        info.bmiHeader.biWidth = int(width)
        info.bmiHeader.biHeight = -int(height)  # top-down rows
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0  # BI_RGB
        info.bmiHeader.biSizeImage = int(width * height * 4)
        bits = ctypes.c_void_p()
        bits_ptr = ctypes.cast(ctypes.byref(bits), ctypes.POINTER(ctypes.c_void_p))
        bitmap = gdi.CreateDIBSection(
            memdc,
            ctypes.byref(info),
            _DIB_RGB_COLORS,
            bits_ptr,
            None,
            0,
        )
        if not bitmap or not bits.value:
            raise OSError(_last_error() or 1, "CreateDIBSection failed")
        old_bitmap = gdi.SelectObject(memdc, bitmap)
        if not old_bitmap:
            raise OSError(_last_error() or 1, "SelectObject failed")

        printer = print_window or calls.user32.PrintWindow
        if not printer(hwnd, memdc, PW_RENDERFULLCONTENT):
            return None
        raw = ctypes.string_at(bits.value, width * height * 4)
        return Image.frombytes("RGB", (width, height), raw, "raw", "BGRX", 0, 1)
    finally:
        if old_bitmap:
            gdi.SelectObject(memdc, old_bitmap)
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(memdc)


class _Win32Calls:
    """ctypes declarations shared by the native window API and GDI tests."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise CaptureError("native Windows capture requires Windows")
        from ctypes import wintypes as wt

        self.wt = wt
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        self.dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        u = self.user32
        u.EnumWindows.argtypes = [self.WNDENUMPROC, wt.LPARAM]
        u.EnumWindows.restype = wt.BOOL
        u.EnumChildWindows.argtypes = [wt.HWND, self.WNDENUMPROC, wt.LPARAM]
        u.EnumChildWindows.restype = wt.BOOL
        u.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
        u.GetWindowThreadProcessId.restype = wt.DWORD
        u.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u.GetWindowRect.restype = wt.BOOL
        u.IsWindow.argtypes = [wt.HWND]
        u.IsWindow.restype = wt.BOOL
        u.IsWindowVisible.argtypes = [wt.HWND]
        u.IsWindowVisible.restype = wt.BOOL
        u.IsIconic.argtypes = [wt.HWND]
        u.IsIconic.restype = wt.BOOL
        u.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
        u.PrintWindow.restype = wt.BOOL
        u.GetGuiResources.argtypes = [wt.HANDLE, wt.DWORD]
        u.GetGuiResources.restype = wt.DWORD

        g = self.gdi32
        g.CreateCompatibleDC.argtypes = [wt.HDC]
        g.CreateCompatibleDC.restype = wt.HDC
        g.CreateDIBSection.argtypes = [
            wt.HDC,
            ctypes.POINTER(_BITMAPINFO),
            wt.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            wt.HANDLE,
            wt.DWORD,
        ]
        g.CreateDIBSection.restype = wt.HBITMAP
        g.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        g.SelectObject.restype = wt.HGDIOBJ
        g.DeleteObject.argtypes = [wt.HGDIOBJ]
        g.DeleteObject.restype = wt.BOOL
        g.DeleteDC.argtypes = [wt.HDC]
        g.DeleteDC.restype = wt.BOOL
        g.PatBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.DWORD]
        g.PatBlt.restype = wt.BOOL

        d = self.dwmapi
        d.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
        d.DwmGetWindowAttribute.restype = ctypes.c_long

        k = self.kernel32
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.OpenProcess.restype = wt.HANDLE
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.CloseHandle.restype = wt.BOOL
        k.GetProcessTimes.argtypes = [
            wt.HANDLE,
            ctypes.POINTER(wt.FILETIME),
            ctypes.POINTER(wt.FILETIME),
            ctypes.POINTER(wt.FILETIME),
            ctypes.POINTER(wt.FILETIME),
        ]
        k.GetProcessTimes.restype = wt.BOOL
        k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        k.QueryFullProcessImageNameW.restype = wt.BOOL
        k.GetCurrentProcess.argtypes = []
        k.GetCurrentProcess.restype = wt.HANDLE


def _handle_int(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, int):
        return value
    raw = getattr(value, "value", None)
    if raw is not None:
        return int(raw)
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class _NativeWindowApi:
    """Default window backend: WindowsAccessibility + MSS + PrintWindow."""

    def __init__(self) -> None:
        from ._win32 import ensure_dpi_aware

        ensure_dpi_aware()
        self._calls = _Win32Calls()

    def list_displays(self) -> list[Any]:
        from .capture.displays import list_displays

        return list_displays()

    def capture_display(self, display: Any) -> Image.Image:
        import mss

        bounds = _normalize_display(display)
        region = {
            "left": bounds.left,
            "top": bounds.top,
            "width": bounds.width,
            "height": bounds.height,
        }
        # MSS objects are thread-affine on Windows; create one per grab.
        try:
            with mss.MSS() as sct:
                shot = sct.grab(region)
            return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        except CaptureError:
            raise
        except Exception as exc:
            raise CaptureError(f"MSS display capture failed: {exc}") from exc

    @staticmethod
    def _accessibility() -> Any:
        name = f"{__package__}.windows_accessibility"
        try:
            return importlib.import_module(name)
        except Exception as exc:  # pragma: no cover - depends on package layout
            raise CaptureError("WindowsAccessibility is required for Private capture") from exc

    def validate_target(self, target: Any) -> Any:
        module = self._accessibility()
        validate = getattr(module, "validate_target", None)
        if not callable(validate):
            raise CaptureError("windows_accessibility.validate_target is unavailable")
        return validate(target)

    def target_windows(self, target: Any) -> list[Any]:
        module = self._accessibility()
        target_windows = getattr(module, "target_windows", None)
        if not callable(target_windows):
            raise CaptureError("windows_accessibility.target_windows is unavailable")
        return list(target_windows(target))

    def _class_name(self, hwnd: int) -> str:
        u = self._calls.user32
        buffer = ctypes.create_unicode_buffer(256)
        length = u.GetClassNameW(hwnd, buffer, len(buffer))
        return buffer.value if length > 0 else ""

    def _get_pid(self, hwnd: int) -> int | None:
        pid = self._calls.wt.DWORD(0)
        self._calls.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) if pid.value else None

    def _window_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
        rect = self._calls.wt.RECT()
        if not self._calls.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))

    def _dwm_bounds(self, hwnd: int) -> tuple[int, int, int, int] | None:
        rect = self._calls.wt.RECT()
        hr = self._calls.dwmapi.DwmGetWindowAttribute(
            hwnd,
            _DWMWA_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if hr == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
        return None

    def _cloaked(self, hwnd: int) -> bool:
        cloaked = self._calls.wt.DWORD(0)
        hr = self._calls.dwmapi.DwmGetWindowAttribute(
            hwnd,
            _DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and bool(cloaked.value)

    def _uwp_child_pid(self, hwnd: int, frame_pid: int | None) -> int | None:
        found: list[int] = []
        calls = self._calls

        def inspect(child: Any, _lparam: Any) -> bool:
            child_hwnd = _handle_int(child)
            if child_hwnd and self._class_name(child_hwnd) == _UWP_CORE_CLASS:
                child_pid = self._get_pid(child_hwnd)
                if child_pid and child_pid != frame_pid:
                    found.append(child_pid)
                    return False
            return True

        callback = calls.WNDENUMPROC(inspect)
        calls.user32.EnumChildWindows(hwnd, callback, 0)
        return found[0] if found else None

    def _effective_owner(self, hwnd: int) -> tuple[int | None, str]:
        class_name = self._class_name(hwnd)
        pid = self._get_pid(hwnd)
        if class_name == _UWP_FRAME_CLASS:
            child_pid = self._uwp_child_pid(hwnd, pid)
            if child_pid is not None:
                pid = child_pid
        return pid, class_name

    def _process_info(self, pid: int) -> tuple[int | None, str]:
        k = self._calls.kernel32
        wt = self._calls.wt
        handle = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None, ""
        try:
            created = wt.FILETIME()
            exited = wt.FILETIME()
            kernel = wt.FILETIME()
            user = wt.FILETIME()
            creation = None
            if k.GetProcessTimes(
                handle,
                ctypes.byref(created),
                ctypes.byref(exited),
                ctypes.byref(kernel),
                ctypes.byref(user),
            ):
                creation = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
            buffer = ctypes.create_unicode_buffer(32768)
            size = wt.DWORD(len(buffer))
            path = buffer.value if k.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) else ""
            return creation, path
        finally:
            k.CloseHandle(handle)

    def verify_window_owner(self, hwnd: int, target: Any) -> bool:
        u = self._calls.user32
        if not u.IsWindow(hwnd) or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
            return False
        if self._cloaked(hwnd):
            return False
        expected = _binding_parts(target)
        if expected.pid is None:
            return False
        owner_pid, _class_name = self._effective_owner(hwnd)
        if owner_pid != expected.pid:
            return False
        if expected.creation is not None:
            actual_creation, _path = self._process_info(owner_pid)
            if actual_creation is None or actual_creation != expected.creation:
                return False
        return True

    def capture_window(self, hwnd: int, target: Any = None) -> CapturedWindow | None:
        u = self._calls.user32
        if not u.IsWindow(hwnd) or u.IsIconic(hwnd) or not u.IsWindowVisible(hwnd):
            return None
        if self._cloaked(hwnd):
            return None
        if target is not None and not self.verify_window_owner(hwnd, target):
            return None
        win_rect = self._window_rect(hwnd)
        if win_rect is None:
            return None
        left, top, right, bottom = win_rect
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0 or width * height > MAX_WINDOW_PIXELS:
            return None
        rendered = _print_window_rgb(hwnd, width, height, self._calls)
        if rendered is None:
            return None

        visible = self._dwm_bounds(hwnd) or win_rect
        crop_left = max(left, min(right - 1, visible[0]))
        crop_top = max(top, min(bottom - 1, visible[1]))
        crop_right = max(crop_left + 1, min(right, visible[2]))
        crop_bottom = max(crop_top + 1, min(bottom, visible[3]))
        cropped = rendered.crop(
            (crop_left - left, crop_top - top, crop_right - left, crop_bottom - top)
        )
        if not _image_has_content(cropped):
            return None
        return CapturedWindow(cropped, (crop_left, crop_top, crop_right, crop_bottom), hwnd)

    def list_windows(self) -> list[ExcludeWindow]:
        u = self._calls.user32
        records: list[ExcludeWindow] = []

        def collect(hwnd_value: Any, _lparam: Any) -> bool:
            hwnd = _handle_int(hwnd_value)
            if not hwnd:
                return True
            if not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd) or self._cloaked(hwnd):
                return True
            bounds = self._dwm_bounds(hwnd) or self._window_rect(hwnd)
            if bounds is None or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
                return True
            pid, class_name = self._effective_owner(hwnd)
            if pid is None:
                return True
            creation, executable = self._process_info(pid)
            records.append(
                ExcludeWindow(
                    hwnd=hwnd,
                    pid=pid,
                    creation=creation,
                    executable=executable,
                    left=bounds[0],
                    top=bounds[1],
                    right=bounds[2],
                    bottom=bounds[3],
                    class_name=class_name,
                )
            )
            return True

        callback = self._calls.WNDENUMPROC(collect)
        ok = u.EnumWindows(callback, 0)
        if not ok:
            error = _last_error()
            if error:
                raise OSError(error, "EnumWindows failed")
        return records

    def close(self) -> None:
        # Capture uses per-frame DIBs with synchronous cleanup; nothing persists.
        return None


class CaptureSession:
    """Thread-safe capture session producing resized JPEG frames.

    ``private=True`` requires a bound WindowsAccessibility ``Target`` and never
    captures the desktop.  Full-screen mode uses MSS and supports best-effort
    post-capture black masking through ``exclude_apps``.
    """

    def __init__(
        self,
        target: Any = None,
        private: bool = False,
        display_index: int = 1,
        max_edge: int = 1280,
        jpeg_quality: int = 70,
        exclude_apps: Sequence[Any] = [],
        window_api: Any = None,
    ) -> None:
        if isinstance(display_index, bool) or not isinstance(display_index, int) or display_index < 1:
            raise ValueError("display_index must be a positive integer")
        if isinstance(max_edge, bool) or not isinstance(max_edge, int) or max_edge < 1:
            raise ValueError("max_edge must be a positive integer")
        if (
            isinstance(jpeg_quality, bool)
            or not isinstance(jpeg_quality, int)
            or not 1 <= jpeg_quality <= 100
        ):
            raise ValueError("jpeg_quality must be an integer from 1 to 100")

        self.target = target
        self.private = bool(private)
        self.display_index = display_index
        self.max_edge = max_edge
        self.jpeg_quality = jpeg_quality
        self.window_api = window_api

        if exclude_apps is None:
            raw_exclude: tuple[Any, ...] = ()
        elif isinstance(exclude_apps, (str, bytes)):
            raw_exclude = (exclude_apps.decode() if isinstance(exclude_apps, bytes) else exclude_apps,)
        else:
            raw_exclude = tuple(exclude_apps)
        self._validate_exclude_specs(raw_exclude)
        self.exclude_apps = raw_exclude

        if self.private:
            if target is None:
                raise ValueError("private capture requires a bound Target")
            if isinstance(target, (str, bytes, bytearray, bool, int)):
                raise ValueError(
                    "private capture requires a WindowsAccessibility Target (pid + creation), "
                    "not an application name or bare pid"
                )
            binding = _binding_parts(target)
            if binding.pid is None or binding.creation is None:
                raise ValueError("private capture target must expose a pid and process creation time")
            self._snapshot = binding
        else:
            self._snapshot = _Binding(None, None)

        self._lock = threading.RLock()
        self._state_lock = threading.RLock()
        # Native screen capture is serialized per session.  Keep this lock
        # separate from _lock so close() can fence a hung native call without
        # waiting for the frame producer.
        self._frame_lock = threading.Lock()
        self._api = window_api
        self._display_raw: Any = None
        self._display: _Display | None = None
        self._started = False
        self._closed = False
        self._target_lost = False
        self.last_error: str | None = None

    @staticmethod
    def _validate_exclude_specs(specs: Sequence[Any]) -> None:
        for item in specs:
            if isinstance(item, str):
                if not item.strip():
                    raise ValueError("exclude_apps entries must not be empty")
                continue
            if isinstance(item, bool):
                raise ValueError("invalid exclude_apps entry")
            if isinstance(item, int):
                if item <= 0:
                    raise ValueError("exclude_apps pid must be positive")
                continue
            if isinstance(item, (bytes, bytearray)):
                raise ValueError("exclude_apps string entries must be text")
            if _binding_parts(item).pid is None:
                raise ValueError("exclude_apps entries must be exe names, pids, or Target bindings")

    @property
    def started(self) -> bool:
        with self._state_lock:
            return self._started

    @property
    def closed(self) -> bool:
        with self._state_lock:
            return self._closed

    @property
    def display_id(self) -> int | None:
        return self._display.id if self._display is not None else None

    def _ensure_api(self) -> Any:
        with self._state_lock:
            if self._api is None and not self._closed:
                self._api = _NativeWindowApi()
            return self._api

    def _validate_target(self) -> bool:
        api = self._ensure_api()
        if api is None:
            self.last_error = "capture session is closed"
            return False
        validate = getattr(api, "validate_target", None)
        if not callable(validate):
            try:
                module = _NativeWindowApi._accessibility()
            except CaptureError as exc:
                self.last_error = str(exc)
                return False
            validate = getattr(module, "validate_target", None)
            if not callable(validate):
                self.last_error = "windows_accessibility.validate_target is unavailable"
                return False
        try:
            result = _call_compatible(validate, ((self.target,),))
        except Exception as exc:
            self.last_error = f"target validation failed: {exc}"
            return False
        if not _interpret_validation(result, self.target):
            self.last_error = "target exited or its pid/creation binding no longer matches"
            return False
        current = _binding_parts(self.target)
        if not _same_binding(self._snapshot, current):
            self.last_error = "target binding changed during the session"
            return False
        return True

    def _latch_target_lost(self) -> None:
        self._target_lost = True
        if not self.last_error:
            self.last_error = "Private target was lost"

    def _select_display(self, api: Any) -> tuple[Any, _Display]:
        list_fn = getattr(api, "list_displays", None)
        if not callable(list_fn):
            displays_attr = getattr(api, "displays", None)
            list_fn = displays_attr if callable(displays_attr) else None
        if not callable(list_fn):
            raise CaptureError("window_api does not provide list_displays()")
        raw_displays = list(list_fn())
        if not raw_displays:
            raise CaptureError("no active display is available")
        normalized = [(_normalize_display(raw, index), raw) for index, raw in enumerate(raw_displays, 1)]
        for display, raw in normalized:
            if display.id == self.display_index:
                return raw, display
        if 1 <= self.display_index <= len(normalized):
            display, raw = normalized[self.display_index - 1]
            return raw, display
        raise CaptureError(f"display {self.display_index} was not found")

    def start(self) -> None:
        with self._lock:
            with self._state_lock:
                if self._closed:
                    raise CaptureError("capture session is closed")
                if self._started:
                    return
            api = self._ensure_api()
            if api is None:
                raise CaptureError("capture session is closed")
            self.last_error = None
            if self.private:
                if not self._validate_target():
                    raise CaptureError(self.last_error or "Private target is not running")
            elif self.exclude_apps:
                if not self._has_exclude_api(api):
                    raise CaptureError(
                        "window_api does not support exclude_apps; refusing to silently ignore exclusions"
                    )
            raw_display, display = self._select_display(api)
            with self._state_lock:
                if self._closed:
                    raise CaptureError("capture session is closed")
                self._display_raw = raw_display
                self._display = display
                self._target_lost = False
                self._started = True

    @staticmethod
    def _has_exclude_api(api: Any) -> bool:
        return any(
            callable(getattr(api, name, None))
            for name in ("list_windows", "exclude_windows", "enumerate_windows")
        )

    def close(self) -> None:
        # Do not acquire _lock here. frame() deliberately keeps native calls
        # outside the state lock, and a hung PrintWindow/MSS call must not
        # prevent shutdown from fencing the session and releasing the backend.
        with self._state_lock:
            if self._closed:
                return
            self._closed = True
            self._started = False
            api = self._api
        if api is not None:
            close_fn = getattr(api, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception as exc:  # pragma: no cover - defensive cleanup
                    self.last_error = f"capture backend close failed: {exc}"

    def stop(self) -> None:
        """Idempotent alias for ``close()``."""
        self.close()

    def __enter__(self) -> "CaptureSession":
        self.start()
        return self

    def __exit__(self, _exc_type: Any, _exc: Any, _tb: Any) -> None:
        self.close()

    def frame(self) -> dict[str, Any] | None:
        with self._frame_lock:
            with self._lock:
                if self.closed:
                    return None
                if not self.started:
                    try:
                        self.start()
                    except CaptureError:
                        if self.closed:
                            return None
                        raise
                if self.closed:
                    return None
                display = self._display
                private = self.private
                target_lost = self._target_lost
            # Native capture can block. Keep _lock free so close() can fence
            # this call and run its backend cleanup independently.
            assert display is not None
            if private:
                if target_lost:
                    return None
                return self._private_frame()
            return self._full_frame()

    def _finish(
        self,
        image: Image.Image,
        region: Sequence[int],
        display_id: int,
        windows: int,
        owner: Any,
    ) -> dict[str, Any]:
        if image.mode != "RGB":
            image = image.convert("RGB")
        output = downscale(image, self.max_edge)
        jpeg = encode_jpeg(output, self.jpeg_quality)
        return {
            "jpeg": jpeg,
            "width": int(output.width),
            "height": int(output.height),
            "region": [int(v) for v in region],
            "display": int(display_id),
            "windows": int(windows),
            "owner": owner,
        }

    def _capture_full_image(self, api: Any) -> Image.Image:
        assert self._display is not None
        display = self._display
        capture = getattr(api, "capture_display", None)
        if callable(capture):
            raw = _call_compatible(capture, ((self._display_raw,), (display.region,), (display,)))
            image = _to_rgb_image(raw)
        else:
            grab = getattr(api, "grab_display", None)
            if callable(grab):
                raw = _call_compatible(grab, ((self._display_raw,), (display.region,), (display,)))
                image = _to_rgb_image(raw)
            else:
                grab = getattr(api, "grab", None)
                if not callable(grab):
                    raise CaptureError("window_api does not provide capture_display()")
                region = {
                    "left": display.left,
                    "top": display.top,
                    "width": display.width,
                    "height": display.height,
                }
                raw = _call_compatible(grab, ((region,), (self._display_raw,)))
                image = _to_rgb_image(raw)
        if image.size != (display.width, display.height):
            raise CaptureError(
                f"display capture returned {image.size[0]}x{image.size[1]}, "
                f"expected {display.width}x{display.height}"
            )
        return image

    @staticmethod
    def _exclude_matches(spec: Any, window: tuple[int, int, Any, str, tuple[int, int, int, int]]) -> bool:
        _hwnd, pid, creation, executable, _bounds = window
        if isinstance(spec, str):
            query = spec.strip()
            if query.lower().startswith("pid:"):
                return pid == _as_int(query[4:].strip())
            numeric = _as_int(query)
            if numeric is not None and query.isdigit():
                return pid == numeric
            exe = executable.replace("/", "\\")
            if not exe:
                return False
            if "\\" in query:
                normalized_query = ntpath.normcase(ntpath.normpath(query.replace("/", "\\")))
                normalized_exe = ntpath.normcase(ntpath.normpath(exe))
                return normalized_query == normalized_exe
            qbase = query.lower()
            ebase = ntpath.basename(exe).lower()
            return ebase == qbase or (ebase.endswith(".exe") and ebase[:-4] == qbase)
        if isinstance(spec, int) and not isinstance(spec, bool):
            return pid == spec
        binding = _binding_parts(spec)
        if binding.pid is None or pid != binding.pid:
            return False
        if binding.creation is not None:
            return creation is not None and creation == binding.creation
        return True

    def _exclude_windows(self, api: Any) -> list[tuple[int, int, Any, str, tuple[int, int, int, int]]]:
        list_fn = None
        for name in ("list_windows", "exclude_windows", "enumerate_windows"):
            candidate = getattr(api, name, None)
            if callable(candidate):
                list_fn = candidate
                break
        if not callable(list_fn):
            raise CaptureError("window_api does not support exclude_apps")
        raw_windows = list(list_fn())
        result = []
        for rec in raw_windows:
            extracted = _extract_exclude_window(rec)
            if extracted is not None:
                result.append(extracted)
        return result

    def _full_frame(self) -> dict[str, Any] | None:
        assert self._display is not None
        api = self._ensure_api()
        if api is None or self.closed:
            return None
        display = self._display
        image = self._capture_full_image(api)
        if self.closed:
            return None
        if self.exclude_apps:
            windows = self._exclude_windows(api)
            matching = [
                window
                for window in windows
                if any(self._exclude_matches(spec, window) for spec in self.exclude_apps)
            ]
            if matching:
                image = image.copy()
                draw = ImageDraw.Draw(image)
                for _hwnd, _pid, _creation, _exe, (left, top, right, bottom) in matching:
                    x0 = max(0, left - display.left)
                    y0 = max(0, top - display.top)
                    x1 = min(display.width, right - display.left)
                    y1 = min(display.height, bottom - display.top)
                    if x1 > x0 and y1 > y0:
                        draw.rectangle((x0, y0, x1 - 1, y1 - 1), fill=(0, 0, 0))
        if self.closed:
            return None
        self.last_error = None
        return self._finish(image, display.region, display.id, 0, None)

    @staticmethod
    def _record_matches_target(view: _WindowView, snapshot: _Binding) -> bool:
        if snapshot.pid is None:
            return False
        if view.owner_pid is not None:
            if view.owner_pid != snapshot.pid:
                return False
            if snapshot.creation is not None and view.owner_creation is not None:
                return snapshot.creation == view.owner_creation
            return True
        if view.direct_pid is not None:
            if view.direct_pid != snapshot.pid:
                # UWP frames may be hosted by ApplicationFrameHost.  Only accept
                # when the accessibility record explicitly attributes the frame.
                owner = _get(view.raw, ("owner",), None)
                if owner is None:
                    return False
                owner_binding = _binding_parts(owner)
                return _same_binding(owner_binding, snapshot)
            if snapshot.creation is not None and view.direct_creation is not None:
                return snapshot.creation == view.direct_creation
            return True
        return False

    def _verify_window(self, api: Any, view: _WindowView) -> bool:
        verify = getattr(api, "verify_window_owner", None)
        if not callable(verify):
            snapshot = self._snapshot
            return snapshot.creation is not None and any(
                pid == snapshot.pid and creation == snapshot.creation
                for pid, creation in (
                    (view.owner_pid, view.owner_creation),
                    (view.direct_pid, view.direct_creation),
                )
            )
        try:
            result = _call_compatible(verify, ((view.hwnd, self.target), (view.hwnd,)))
        except Exception as exc:
            self.last_error = f"window owner verification failed: {exc}"
            return False
        return bool(result)

    def _call_capture_window(self, api: Any, view: _WindowView) -> Any:
        fn = None
        for name in ("capture_window", "render_window", "print_window"):
            candidate = getattr(api, name, None)
            if callable(candidate):
                fn = candidate
                break
        if not callable(fn):
            raise CaptureError("window_api does not provide capture_window()")
        return _call_compatible(
            fn,
            (
                (view.hwnd, self.target),
                (view.hwnd,),
                (view.raw,),
            ),
        )

    @staticmethod
    def _normalize_capture_result(
        result: Any,
        default_bounds: tuple[int, int, int, int],
    ) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
        if result is None:
            return None
        image: Any = None
        bounds_raw: Any = None
        if isinstance(result, CapturedWindow):
            image, bounds_raw = result.image, result.bounds
        elif isinstance(result, tuple) and len(result) == 2:
            image, bounds_raw = result
        elif isinstance(result, Mapping) and "image" in result:
            image = result["image"]
            bounds_raw = result.get("bounds", result.get("rect"))
        elif hasattr(result, "image"):
            image = getattr(result, "image")
            bounds_raw = getattr(result, "bounds", getattr(result, "rect", None))
        else:
            image = result
        img = _to_rgb_image(image)
        if img.width <= 0 or img.height <= 0:
            return None
        if bounds_raw is None:
            bounds = default_bounds
            if (bounds[2] - bounds[0], bounds[3] - bounds[1]) != img.size:
                return None
        else:
            bounds = _normalize_bounds_value(bounds_raw, img.size)
            if bounds is None:
                return None
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            return None
        if (bounds[2] - bounds[0], bounds[3] - bounds[1]) != img.size:
            return None
        return img, bounds

    @staticmethod
    def _clip_to_display(
        image: Image.Image,
        bounds: tuple[int, int, int, int],
        display: _Display,
    ) -> tuple[Image.Image, tuple[int, int, int, int]] | None:
        left = max(bounds[0], display.left)
        top = max(bounds[1], display.top)
        right = min(bounds[2], display.right)
        bottom = min(bounds[3], display.bottom)
        if right <= left or bottom <= top:
            return None
        box = (left - bounds[0], top - bounds[1], right - bounds[0], bottom - bounds[1])
        if box[2] > image.width or box[3] > image.height:
            return None
        clipped = image if box == (0, 0, image.width, image.height) else image.crop(box)
        if not _image_has_content(clipped):
            return None
        return clipped, (left, top, right, bottom)

    def _private_frame(self) -> dict[str, Any] | None:
        assert self._display is not None
        api = self._ensure_api()
        if api is None or self.closed:
            return None
        display = self._display
        self.last_error = None

        if not self._validate_target():
            self._latch_target_lost()
            return None
        target_windows = getattr(api, "target_windows", None)
        if not callable(target_windows):
            try:
                module = _NativeWindowApi._accessibility()
            except CaptureError as exc:
                self.last_error = str(exc)
                return None
            target_windows = getattr(module, "target_windows", None)
            if not callable(target_windows):
                self.last_error = "windows_accessibility.target_windows is unavailable"
                return None
        try:
            raw_windows = list(_call_compatible(target_windows, ((self.target,),)))
        except Exception as exc:
            if not self._validate_target():
                self._latch_target_lost()
            else:
                self.last_error = f"target_windows failed: {exc}"
            return None

        seen: set[int] = set()
        candidates: list[_WindowView] = []
        for rec in raw_windows:
            view = _extract_window(rec)
            if view is None or view.hwnd in seen:
                continue
            seen.add(view.hwnd)
            if not view.visible or view.minimized or view.cloaked or not view.on_screen:
                continue
            if not self._record_matches_target(view, self._snapshot):
                continue
            if view.right <= display.left or view.left >= display.right:
                continue
            if view.bottom <= display.top or view.top >= display.bottom:
                continue
            candidates.append(view)

        if not candidates:
            self.last_error = "Private target has no visible window on the selected display"
            return None

        # target_windows is front-to-back; paint in reverse so front windows win.
        captured: list[tuple[Image.Image, tuple[int, int, int, int]]] = []
        for view in candidates:
            if self._target_lost or self.closed:
                return None
            if not self._validate_target():
                self._latch_target_lost()
                return None
            if not self._verify_window(api, view):
                continue
            try:
                raw_capture = self._call_capture_window(api, view)
            except Exception as exc:
                self.last_error = f"window {view.hwnd} capture failed: {exc}"
                continue
            if raw_capture is None:
                self.last_error = f"window {view.hwnd} produced no usable content"
                continue
            if not self._validate_target():
                self._latch_target_lost()
                return None
            if not self._verify_window(api, view):
                continue
            normalized = self._normalize_capture_result(raw_capture, view.bounds)
            if normalized is None:
                self.last_error = f"window {view.hwnd} returned invalid bounds or pixels"
                continue
            if self.closed:
                return None
            image, bounds = normalized
            clipped = self._clip_to_display(image, bounds, display)
            if clipped is None:
                continue
            captured.append(clipped)

        if not captured:
            if self.last_error is None:
                self.last_error = "no target window produced usable on-screen content"
            return None

        x1 = min(bounds[0] for _image, bounds in captured)
        y1 = min(bounds[1] for _image, bounds in captured)
        x2 = max(bounds[2] for _image, bounds in captured)
        y2 = max(bounds[3] for _image, bounds in captured)
        rx1 = max(display.left, x1 - CROP_PADDING)
        ry1 = max(display.top, y1 - CROP_PADDING)
        rx2 = min(display.right, x2 + CROP_PADDING)
        ry2 = min(display.bottom, y2 + CROP_PADDING)
        if rx2 <= rx1 or ry2 <= ry1:
            return None
        if self.closed:
            return None
        # Allocate only the target crop, never a full 4K/8K display canvas.
        canvas = Image.new("RGB", (rx2 - rx1, ry2 - ry1), (0, 0, 0))
        for image, bounds in reversed(captured):
            canvas.paste(image, (bounds[0] - rx1, bounds[1] - ry1))
        region = [rx1, ry1, rx2 - rx1, ry2 - ry1]
        self.last_error = None
        return self._finish(canvas, region, display.id, len(captured), self.target)
