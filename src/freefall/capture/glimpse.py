"""Headless capture backend for agent hosts without a desktop.

Upstream Freefall's Python CLI captures a real macOS/Windows display, so on
a headless Linux host (a personal-agent VM, CI, a container) even the
offline ``fake:demo`` dry run dies before the first frame. This backend
closes that gap without pretending to be a real screen:

- With no image configured it renders a small synthetic desktop, so the
  planner, safety gate, executor (dry-run) and MCP brain can be exercised
  end to end offline.
- With ``--glimpse-image PATH`` (or ``FREEFALL_GLIMPSE_IMAGE``) it serves
  screenshot files the host agent obtained through its own tools: one
  image, or a directory of images cycled in name order. The host stays in
  charge of where pixels come from and of any real input; Freefall only
  plans against them.

The CLI refuses ``--live`` with this backend: a simulated or file-fed
screen must never drive real mouse/keyboard injection.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from PIL import Image, ImageDraw

from ..types import DisplayGeometry
from .gate import downscale

DEFAULT_SIZE = (1280, 800)
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def synthetic_display(width: int = DEFAULT_SIZE[0], height: int = DEFAULT_SIZE[1]) -> DisplayGeometry:
    """Geometry for the simulated display: origin (0, 0), scale 1."""
    return DisplayGeometry(
        display_id=0,
        x=0.0,
        y=0.0,
        width_pt=float(width),
        height_pt=float(height),
        scale=1.0,
        is_main=True,
    )


class GlimpseBackend:
    """Capture backend that needs no OS screen. See module docstring."""

    name = "glimpse"
    simulated = True

    def __init__(self, image_path: str | Path | None = None):
        raw = image_path or os.environ.get("FREEFALL_GLIMPSE_IMAGE") or None
        self._paths: list[Path] = []
        self._index = 0
        self._grabs = 0
        self._lock = threading.Lock()
        if raw:
            path = Path(raw).expanduser()
            if path.is_dir():
                self._paths = sorted(
                    p for p in path.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES
                )
                if not self._paths:
                    raise ValueError(f"--glimpse-image: no images ({', '.join(sorted(IMAGE_SUFFIXES))}) in {path}")
            elif path.is_file():
                self._paths = [path]
            else:
                raise ValueError(f"--glimpse-image: no such file or directory: {path}")
        self.display = self._display_for_first_image()

    def _display_for_first_image(self) -> DisplayGeometry:
        if not self._paths:
            return synthetic_display()
        try:
            with Image.open(self._paths[0]) as img:
                width, height = img.size
        except Exception as exc:
            raise ValueError(f"--glimpse-image: cannot read {self._paths[0]}: {exc}") from exc
        return synthetic_display(width, height)

    def grab(self, display: DisplayGeometry, max_edge: int) -> Image.Image:
        with self._lock:
            self._grabs += 1
            grabs = self._grabs
            path = None
            if self._paths:
                path = self._paths[self._index % len(self._paths)]
                self._index += 1
        if path is not None:
            with Image.open(path) as img:
                frame = img.convert("RGB")
            target = (int(display.width_pt), int(display.height_pt))
            if frame.size != target:
                frame = frame.resize(target, Image.Resampling.BILINEAR)
            return downscale(frame, max_edge)
        return downscale(self._synthetic_frame(display, grabs), max_edge)

    @staticmethod
    def _synthetic_frame(display: DisplayGeometry, grabs: int) -> Image.Image:
        w, h = int(display.width_pt), int(display.height_pt)
        img = Image.new("RGB", (w, h), (232, 238, 245))
        draw = ImageDraw.Draw(img)
        # A simple light-themed window with a centred button, so scripted
        # demos that click the middle land on something visible.
        margin_x, margin_y = w // 8, h // 8
        draw.rounded_rectangle(
            [margin_x, margin_y, w - margin_x, h - margin_y], radius=18, fill=(255, 255, 255), outline=(180, 190, 205)
        )
        draw.rectangle([margin_x, margin_y, w - margin_x, margin_y + 44], fill=(219, 228, 240))
        draw.text((margin_x + 18, margin_y + 16), "Freefall - Glimpse headless demo", fill=(35, 48, 66))
        draw.text(
            (margin_x + 18, margin_y + 70),
            "Simulated screen. Dry-run only: no real input is injected.",
            fill=(90, 105, 125),
        )
        bw, bh = 220, 56
        bx, by = (w - bw) // 2, (h - bh) // 2
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=12, fill=(64, 120, 220))
        draw.text((bx + 78, by + 22), "Demo button", fill=(255, 255, 255))
        draw.rectangle([0, h - 36, w, h], fill=(205, 216, 230))
        draw.text((14, h - 24), f"glimpse backend - frame {grabs}", fill=(70, 85, 105))
        return img
