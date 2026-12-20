"""Pure-Pillow image helpers: downscale, JPEG encode and change gating."""

from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageStat

THUMB = (96, 60)
# 12x10 grid on the 96x60 thumbnail (8x6 px tiles) so control-sized changes
# (buttons, checkboxes, text fields) are not washed out by whole-screen mean (#2298).
_TILE_GRID = (12, 10)
_TILE_THRESHOLD_SCALE = 2.0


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


def max_tile_diff(a: Image.Image | None, b: Image.Image, grid: tuple[int, int] = _TILE_GRID) -> float:
    """Highest per-tile mean absolute difference across `grid` (cols, rows), 0..255."""
    if a is None:
        return 255.0
    diff = ImageChops.difference(a, b)
    w, h = diff.size
    cols, rows = grid
    tw, th = max(1, w // cols), max(1, h // rows)
    raw = diff.tobytes()
    best = 0.0
    for r in range(rows):
        y0 = r * th
        y1 = h if r + 1 == rows else min(h, y0 + th)
        if y0 >= y1:
            break
        for c in range(cols):
            x0 = c * tw
            x1 = w if c + 1 == cols else min(w, x0 + tw)
            if x0 >= x1:
                break
            total = 0
            for y in range(y0, y1):
                row_off = y * w
                total += sum(raw[row_off + x0 : row_off + x1])
            mean = total / ((y1 - y0) * (x1 - x0))
            if mean > best:
                best = mean
    return float(best)


class ChangeGate:
    """Keep a frame when it differs enough from the last changed frame (either
    across the whole thumbnail or within a local control-sized tile), or when
    `heartbeat_s` has passed so the model never works from a stale view.

    Heartbeat-only keeps advance `last_thumb` / `last_kept_t` without resetting
    `last_changed_thumb`, so slow gradual changes still accumulate (#2298)."""

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0):
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self.last_thumb: Image.Image | None = None
        self.last_changed_thumb: Image.Image | None = None
        self.last_kept_t: float | None = None

    def check(self, img: Image.Image, t: float) -> tuple[bool, bool, float]:
        """Return (keep, changed, score)."""
        th = thumbnail(img)
        baseline = self.last_changed_thumb
        score = diff_score(baseline, th)
        changed = score >= self.threshold
        if not changed:
            changed = max_tile_diff(baseline, th) >= self.threshold * _TILE_THRESHOLD_SCALE
        heartbeat = self.last_kept_t is None or (t - self.last_kept_t) >= self.heartbeat_s
        keep = changed or heartbeat
        if changed:
            self.last_changed_thumb = th
        if keep:
            self.last_thumb = th
            self.last_kept_t = t
        return keep, changed, score
