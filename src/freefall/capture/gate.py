"""Pure-Pillow image helpers: downscale, JPEG encode and change gating."""

from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageStat

THUMB = (96, 60)


def fit_size(width: int, height: int, max_edge: int) -> tuple[int, int]:
    """Size with the long edge capped at max_edge, aspect kept, never upscaled."""
    long_edge = max(width, height)
    if long_edge <= max_edge:
        return width, height
    s = max_edge / long_edge
    return max(1, round(width * s)), max(1, round(height * s))


def downscale(img: Image.Image, max_edge: int) -> Image.Image:
    size = fit_size(img.width, img.height, max_edge)
    if size == img.size:
        return img
    return img.resize(size, Image.Resampling.BILINEAR)


def encode_jpeg(img: Image.Image, quality: int = 70) -> bytes:
    if img.mode != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def thumbnail(img: Image.Image) -> Image.Image:
    return img.convert("L").resize(THUMB, Image.Resampling.BILINEAR)


def diff_score(a: Image.Image | None, b: Image.Image) -> float:
    """Mean absolute difference of two gray thumbnails, 0..255. None -> 255."""
    if a is None:
        return 255.0
    return float(ImageStat.Stat(ImageChops.difference(a, b)).mean[0])


def max_tile_diff_score(a: Image.Image | None, b: Image.Image) -> float:
    """Highest mean absolute difference of two gray thumbnails over any 8x6
    window, 0..255. None -> 255. The windows overlap by half on both axes, so a
    small change on a corner or an edge is not split between them."""
    if a is None:
        return 255.0
    # Means of 4x3 cells; four neighbours make one window.
    cells = ImageChops.difference(a, b).convert("F").reduce((4, 3))
    w, h = cells.size
    v = memoryview(cells.tobytes()).cast("f")
    corners = (y * w + x for y in range(h - 1) for x in range(w - 1))
    # A cell mean is a sum of 12 whole numbers over 12, so 12 times the four
    # means is the window's exact total; the score is that total over 48.
    return round(12 * max(v[i] + v[i + 1] + v[i + w] + v[i + w + 1] for i in corners)) / 48


class ChangeGate:
    """Keep a frame when a localized change exceeds `threshold` since the last
    changed frame, or when `heartbeat_s` has passed so the model never works
    from a stale view."""

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0):
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self.last_changed_thumb: Image.Image | None = None
        self.last_kept_t: float | None = None

    def check(self, img: Image.Image, t: float) -> tuple[bool, bool, float]:
        """Return (keep, changed, score)."""
        th = thumbnail(img)
        score = max_tile_diff_score(self.last_changed_thumb, th)
        changed = score >= self.threshold
        heartbeat = self.last_kept_t is None or (t - self.last_kept_t) >= self.heartbeat_s
        keep = changed or heartbeat
        if changed:
            self.last_changed_thumb = th
        if keep:
            self.last_kept_t = t
        return keep, changed, score
