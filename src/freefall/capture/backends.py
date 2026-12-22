"""Screen grab backends. Each returns a PIL image already at the target size.

- ScreenCaptureKit (macOS 14+): SCScreenshotManager with an SCContentFilter
  that can exclude apps by bundle id. The GPU scales to the target size, so a
  5K display costs about the same as a 1280 px one.
- mss: portable fallback (CGWindowListCreateImage on macOS). Scales on CPU.
"""

from __future__ import annotations

import sys
import threading
import time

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
        import ScreenCaptureKit as SCK

        # The module exists on macOS 12 and 13, SCScreenshotManager does not:
        # without this check the first grab fails with an AttributeError.
        if not hasattr(SCK, "SCScreenshotManager"):
            raise CaptureError("ScreenCaptureKit on this Mac has no SCScreenshotManager (macOS 14 or newer is needed)")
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
        try:
            return _cgimage_to_pil(image)
        except Exception as exc:
            raise CaptureError(f"could not read the captured image: {exc}") from exc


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
        try:
            with self._mss() as sct:
                shot = sct.grab(region)
        except Exception as exc:
            # A refused permission or a display that went away is mss raising its
            # own error type; callers only handle CaptureError.
            raise CaptureError(f"mss could not capture display {display.display_id}: {exc}") from exc
        # ScreenShot.bgra copies the whole buffer. Pillow can read raw directly
        # and still give us an independent RGB image.
        pixels = getattr(shot, "raw", None)
        if pixels is None:
            pixels = shot.bgra
        try:
            img = Image.frombytes("RGB", shot.size, pixels, "raw", "BGRX")
        except (TypeError, ValueError) as exc:
            raise CaptureError(f"mss returned a frame this build cannot read: {exc}") from exc
        return downscale(img, max_edge)


MAC_ONLY_BACKENDS = ("sck", "screencapturekit")


def make_backend(prefer: str = "auto", exclude_bundle_ids: list[str] | None = None):
    """Pick a capture backend, or raise CaptureError saying why none can run.

    `auto` takes ScreenCaptureKit on macOS and falls back to mss. A backend the
    caller named is never silently replaced. Excluding apps by bundle id is a
    ScreenCaptureKit feature: mss captures the whole display, so a run that asked
    for exclusions is refused rather than quietly sending those apps' pixels.
    """
    exclude = sorted(set(exclude_bundle_ids or []))
    prefer = (prefer or "auto").strip().lower()
    errors: list[str] = []
    if prefer in MAC_ONLY_BACKENDS and sys.platform != "darwin":
        raise CaptureError(f"{prefer} is macOS-only; this platform captures with mss (--capture-backend mss)")
    if sys.platform == "win32":
        if exclude:
            raise CaptureError("--exclude-app requires macOS. Windows captures the entire selected display.")
        if prefer == "auto":
            prefer = "mss"
    if prefer in ("auto", *MAC_ONLY_BACKENDS):
        try:
            return SCKBackend(exclude or None)
        except Exception as exc:  # pyobjc missing, or macOS < 14
            errors.append(f"sck: {exc}")
    if prefer in ("auto", "mss"):
        if exclude:
            raise CaptureError(
                "mss captures the whole display and cannot exclude apps by bundle id, "
                f"but this run asked to exclude {', '.join(exclude)}. "
                "ScreenCaptureKit on macOS 14 or newer is the only backend that can: "
                "drop --exclude-app (or FREEFALL_EXCLUDE_BUNDLE_IDS) to capture everything with mss."
            )
        try:
            return MSSBackend()
        except Exception as exc:
            errors.append(f"mss: {exc}")
    raise CaptureError("; ".join(errors) or f"unknown capture backend {prefer}")
