"""Annotate a model-bound copy only. Keep the screen used for verification clean."""

from __future__ import annotations

import time
from dataclasses import replace
from io import BytesIO
from typing import Callable, NamedTuple

from PIL import Image, ImageDraw

from ..types import Frame


class GazeCircle(NamedTuple):
    x: int
    y: int
    radius: int = 16


Gaze = Callable[[Frame], GazeCircle | None]
GAZE_HINT = """
Resolving references to visible items
- Use gaze only when a black-outlined magenta ring appears on the latest screen. It marks approximate gaze. Never treat the overlay as a control or blindly click its center.
- Follow explicit targets first, including names, positions, and requests about the mouse cursor. For "打开这个", "open this", or similar vague requests, prefer the matching item containing or nearest the ring's center over the cursor, keyboard focus, or first result.
- In an X feed with several posts, "打开这个" refers to the whole post under the ring. Target its body or timestamp. Only target an embedded link, profile, image, or action button if requested.
- Keep the chosen target even if the user looks elsewhere. If the target remains unclear, ask a brief question. Gaze alone never requests or authorizes an action.
"""


class FrameGaze:
    """Only the most recent hint, tied to the exact frame the client mapped."""

    def __init__(self) -> None:
        self.seq = -1
        self.point: GazeCircle | None = None
        self.updated = 0.0

    def update(self, frame: Frame, value: object) -> None:
        self.seq = frame.seq
        self.updated = time.monotonic()
        self.point = None
        if (
            isinstance(value, list)
            and len(value) == 3
            and all(type(v) is int for v in value)
            and 0 <= value[0] < frame.width
            and 0 <= value[1] < frame.height
            and 8 <= value[2] <= 64
        ):
            self.point = GazeCircle(*value)

    def __call__(self, frame: Frame) -> GazeCircle | None:
        if frame.seq == self.seq and time.monotonic() - self.updated <= 0.75:
            return self.point
        return None


def mark_gaze(frame: Frame, point: GazeCircle, decoded: Image.Image | None = None) -> Frame:
    """Leave the center unobstructed. The client reserves the entire radius in private mode."""
    x, y, radius = point
    if decoded is None:
        with Image.open(BytesIO(frame.jpeg)) as src:
            img = src.convert("RGB")
    else:
        img = decoded.copy()  # Live keeps the original for its next diff
    draw = ImageDraw.Draw(img)
    stroke = min(4, radius // 4)
    for r, color, width in ((radius, "black", stroke + 2), (radius - 1, "#ff17c8", stroke)):
        draw.ellipse((x - r, y - r, x + r - 1, y + r - 1), outline=color, width=width)
    buf = BytesIO()
    img.save(buf, "JPEG", quality=90, subsampling=0)
    return replace(frame, jpeg=buf.getvalue())
