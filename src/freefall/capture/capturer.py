"""Continuous change-gated capture loop on a background thread."""

from __future__ import annotations

import threading
import time
from typing import Callable

from PIL import Image

from ..clock import SessionClock
from ..types import DisplayGeometry, Frame
from .backends import CaptureError
from .gate import ChangeGate, encode_jpeg, fit_size
from .ring import FrameRing


def frame_problem(img: Image.Image, display: DisplayGeometry, max_edge: int) -> str | None:
    """What is wrong with a frame the backend returned, or None.

    Both backends promise an RGB image already at the target size. A frame that
    is smaller or clipped covers a different part of the screen than the display
    the planner's coordinates are normalised against, so every click lands off.
    """
    if img.mode != "RGB":
        return f"the backend returned a {img.mode} frame, not RGB"
    # The whole display, at its pixel size or at its point size: both cover the
    # same area. Anything else is a clipped or resized frame.
    points = fit_size(int(display.width_pt), int(display.height_pt), max_edge)
    pixels = fit_size(int(display.width_pt * display.scale), int(display.height_pt * display.scale), max_edge)
    if img.size not in (points, pixels):
        return (
            f"the backend returned a {img.width}x{img.height} frame for a display that is "
            f"{pixels[0]}x{pixels[1]} pixels; a clipped frame puts every click in the wrong place"
        )
    return None


class Capturer:
    """Grabs the chosen display at up to `fps`, keeps changed (or heartbeat)
    frames, encodes them to JPEG and pushes them into a FrameRing."""

    def __init__(
        self,
        backend,
        display: DisplayGeometry,
        clock: SessionClock,
        ring: FrameRing | None = None,
        *,
        fps: float = 4.0,
        max_edge: int = 1280,
        jpeg_quality: int = 70,
        gate: ChangeGate | None = None,
        on_frame: Callable[[Frame], None] | None = None,
        on_capture_lost: Callable[[], None] | None = None,
    ):
        self.backend = backend
        self.display = display
        self.clock = clock
        self.ring = ring or FrameRing()
        self.fps = fps
        self.max_edge = max_edge
        self.jpeg_quality = jpeg_quality
        self.gate = gate or ChangeGate()
        self.on_frame = on_frame
        self.on_capture_lost = on_capture_lost
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.stats = {"grabs": 0, "kept": 0, "errors": 0, "grab_ms": 0.0, "encode_ms": 0.0}
        self.last_error: str | None = None

    def capture_once(self) -> Frame | None:
        t = self.clock.now()
        t0 = time.monotonic()
        img: Image.Image = self.backend.grab(self.display, self.max_edge)
        t1 = time.monotonic()
        self.stats["grabs"] += 1
        problem = frame_problem(img, self.display, self.max_edge)
        if problem is not None:
            raise CaptureError(problem)
        self.stats["grab_ms"] = round((t1 - t0) * 1000, 1)
        keep, changed, score = self.gate.check(img, t)
        if not keep:
            # The screen still matches the newest kept frame: record that so the
            # observation clock measures real staleness, not gate hold time.
            newest = self.ring.newest()
            if newest is not None:
                newest.meta["verified_t"] = t
            return None
        jpeg = encode_jpeg(img, self.jpeg_quality)
        self.stats["encode_ms"] = round((time.monotonic() - t1) * 1000, 1)
        self.stats["kept"] += 1
        frame = Frame(
            jpeg=jpeg,
            width=img.width,
            height=img.height,
            t=t,
            display=self.display,
            changed=changed,
            diff=round(score, 2),
            meta={"grab_ms": self.stats["grab_ms"], "encode_ms": self.stats["encode_ms"], "backend": self.backend.name},
        )
        self.ring.push(frame)
        if self.on_frame:
            self.on_frame(frame)
        return frame

    def _run(self) -> None:
        period = 1.0 / max(self.fps, 0.1)
        while not self._stop.is_set():
            start = time.monotonic()
            try:
                self.capture_once()
            except Exception as exc:
                self.stats["errors"] += 1
                self.last_error = str(exc)
                # Before the first frame there is no stale observation to act on.
                if self.on_capture_lost is not None and not self._stop.is_set() and self.ring.newest() is not None:
                    self.on_capture_lost()
                    break
            elapsed = time.monotonic() - start
            self._stop.wait(max(0.0, period - elapsed))

    def start(self) -> "Capturer":
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="freefall-capture", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None
