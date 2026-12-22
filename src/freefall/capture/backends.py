"""Screen grab backends. Each returns a PIL image already at the target size.

- ScreenCaptureKit (macOS 14+): SCScreenshotManager with an SCContentFilter
  that can exclude apps by bundle id. The GPU scales to the target size, so a
  5K display costs about the same as a 1280 px one.
- mss: portable fallback (CGWindowListCreateImage on macOS). Scales on CPU.
- cua-driver (opt-in): captures a background window or desktop via a local
  `cua-driver mcp` process (`get_window_state` / `get_desktop_state`).
"""

from __future__ import annotations

import base64
import io
import sys
import threading
import time
from pathlib import Path

from PIL import Image

from ..types import DisplayGeometry
from .gate import downscale, fit_size


class CaptureError(RuntimeError):
    pass


def _cgimage_to_pil(cgimage) -> Image.Image:
    import Quartz as Q

    w = Q.CGImageGetWidth(cgimage)
    h = Q.CGImageGetHeight(cgimage)
    bpr = Q.CGImageGetBytesPerRow(cgimage)
    data = Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(cgimage))
    img = Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", bpr, 1)
    return img.convert("RGB")


def _wait(fn, timeout: float = 5.0):
    """Call an ObjC API that takes a completion handler; block for its result."""
    done = threading.Event()
    box: dict = {}

    def handler(*args):
        box["args"] = args
        done.set()

    fn(handler)
    if not done.wait(timeout):
        raise CaptureError("ScreenCaptureKit timed out")
    return box["args"]


class SCKBackend:
    name = "screencapturekit"

    def __init__(self, exclude_bundle_ids: list[str] | None = None, shows_cursor: bool = True):
        import ScreenCaptureKit  # noqa: F401  (import check)

        self.exclude = set(exclude_bundle_ids or [])
        self.shows_cursor = shows_cursor
        self._filter = None
        self._filter_display: int | None = None
        self._filter_at = 0.0

    def _content(self):
        import ScreenCaptureKit as SCK

        content, error = _wait(
            lambda h: (
                SCK.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                    False, True, h
                )
            )
        )
        if content is None:
            raise CaptureError(f"no shareable content (Screen Recording permission?): {error}")
        return content

    def _get_filter(self, display: DisplayGeometry):
        import ScreenCaptureKit as SCK

        now = time.monotonic()
        if self._filter is not None and self._filter_display == display.display_id and now - self._filter_at < 5.0:
            return self._filter
        content = self._content()
        sc_display = next((d for d in content.displays() if int(d.displayID()) == display.display_id), None)
        if sc_display is None:
            raise CaptureError(f"display {display.display_id} not shareable")
        apps = [a for a in content.applications() if a.bundleIdentifier() in self.exclude]
        self._filter = SCK.SCContentFilter.alloc().initWithDisplay_excludingApplications_exceptingWindows_(
            sc_display, apps, []
        )
        self._filter_display = display.display_id
        self._filter_at = now
        return self._filter

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        import ScreenCaptureKit as SCK

        filt = self._get_filter(display)
        w, h = fit_size(int(display.width_pt * display.scale), int(display.height_pt * display.scale), max_edge)
        cfg = SCK.SCStreamConfiguration.alloc().init()
        cfg.setWidth_(w)
        cfg.setHeight_(h)
        cfg.setShowsCursor_(self.shows_cursor)
        cfg.setScalesToFit_(True)
        image, error = _wait(
            lambda hnd: SCK.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(filt, cfg, hnd)
        )
        if image is None:
            raise CaptureError(f"capture failed: {error}")
        return _cgimage_to_pil(image)


class MSSBackend:
    name = "mss"

    def __init__(self) -> None:
        import mss

        # mss objects are thread-affine on Windows (capture runs on the
        # Capturer thread), so create one per grab instead of sharing it.
        self._mss = mss.MSS

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        region = {
            "left": int(display.x),
            "top": int(display.y),
            "width": int(display.width_pt),
            "height": int(display.height_pt),
        }
        with self._mss() as sct:
            shot = sct.grab(region)
        # ScreenShot.bgra copies the whole buffer. Pillow can read raw directly
        # and still give us an independent RGB image.
        pixels = getattr(shot, "raw", None)
        if pixels is None:
            pixels = shot.bgra
        img = Image.frombytes("RGB", shot.size, pixels, "raw", "BGRX")
        return downscale(img, max_edge)


class CuaDriverCaptureBackend:
    """Opt-in capture backend using a local `cua-driver` MCP process.

    Captures either a specific background window (`get_window_state`) or the
    desktop (`get_desktop_state`) without raising or focusing the target.
    """

    name = "cua-driver"

    def __init__(
        self,
        *,
        client=None,
        binary_path: str | Path | None = None,
        data_dir: str | Path | None = None,
        auto_install: bool = False,
        target=None,
    ) -> None:
        from ..act.cua_driver import CuaDriverTarget
        from ..act.cua_driver_client import CuaDriverClient
        from ..act.cua_driver_install import resolve_binary

        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            exe = resolve_binary(
                explicit_path=binary_path,
                data_dir=data_dir,
                auto_install=auto_install,
            )
            self._client = CuaDriverClient(binary_path=exe)
            self._owns_client = True
        self.target = target or CuaDriverTarget(kind="desktop")

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        if self.target.kind == "window":
            result = self._client.call_tool(
                "get_window_state",
                {
                    "pid": self.target.pid,
                    "window_id": self.target.window_id,
                    "include_accessibility_tree": False,
                    "include_screenshot": True,
                    "max_image_dimension": max_edge,
                },
            )
        else:
            result = self._client.call_tool(
                "get_desktop_state",
                {"max_image_dimension": max_edge},
            )
        content = result.get("content")
        if not isinstance(content, list):
            raise CaptureError("cua-driver capture returned no content")
        for item in content:
            if isinstance(item, dict) and item.get("type") == "image" and item.get("data"):
                try:
                    raw = base64.b64decode(str(item["data"]))
                    with Image.open(io.BytesIO(raw)) as decoded:
                        img = decoded.convert("RGB")
                except Exception as exc:
                    raise CaptureError(f"cua-driver returned invalid image bytes: {exc}") from exc
                out = downscale(img, max_edge)
                if display is not None:
                    # Keep Mapping 1:1 with the screenshot pixels cua-driver returned
                    # (the driver maps session coordinates back to native window/desktop pixels).
                    display.x = 0.0
                    display.y = 0.0
                    display.width_pt = float(out.width)
                    display.height_pt = float(out.height)
                    display.scale = 1.0
                return out
        raise CaptureError("cua-driver capture response contained no image")

    def close(self) -> None:
        if self._owns_client:
            self._client.close()


def make_backend(
    prefer: str = "auto",
    exclude_bundle_ids: list[str] | None = None,
    **kwargs,
):
    if prefer == "cua-driver":
        if exclude_bundle_ids:
            raise CaptureError("--exclude-app is not supported with --capture-backend cua-driver")
        try:
            return CuaDriverCaptureBackend(**kwargs)
        except Exception as exc:
            raise CaptureError(f"cua-driver: {exc}") from exc
    errors = []
    if sys.platform == "win32":
        if exclude_bundle_ids:
            raise CaptureError("--exclude-app requires macOS. Windows captures the entire selected display.")
        if prefer in ("sck", "screencapturekit"):
            raise CaptureError("sck is macOS-only; use --capture-backend mss on Windows")
        if prefer == "auto":
            prefer = "mss"
    if prefer in ("auto", "sck", "screencapturekit"):
        try:
            return SCKBackend(exclude_bundle_ids)
        except Exception as exc:  # pyobjc missing or macOS < 14
            errors.append(f"sck: {exc}")
    if prefer in ("auto", "mss"):
        try:
            return MSSBackend()
        except Exception as exc:
            errors.append(f"mss: {exc}")
    raise CaptureError("; ".join(errors) or f"unknown capture backend {prefer}")
