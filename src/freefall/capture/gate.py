"""Pure-Pillow image helpers: downscale, JPEG encode and change gating."""

from __future__ import annotations

import io

from PIL import Image, ImageChops, ImageStat

THUMB = (96, 60)
TILE_GRID = (12, 10)  # 8x6 thumbnail pixels per tile; divides THUMB evenly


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


def _grid_max_diff(raw: bytes, w: int, h: int, cols: int, rows: int, tw: int, th: int, ox: int, oy: int) -> float:
    best = 0.0
    n_rows = rows - 1 if oy and rows > 1 else rows
    n_cols = cols - 1 if ox and cols > 1 else cols
    for r in range(n_rows):
        y0 = oy + r * th
        y1 = h if r == n_rows - 1 else y0 + th
        ch = y1 - y0
        for c in range(n_cols):
            x0 = ox + c * tw
            x1 = w if c == n_cols - 1 else x0 + tw
            cw = x1 - x0
            total = sum(sum(raw[i : i + cw]) for i in range(y0 * w + x0, y1 * w + x0, w))
            s = total / (cw * ch)
            if s > best:
                best = s
    return best


def max_tile_diff_score(a: Image.Image | None, b: Image.Image, grid: tuple[int, int] = TILE_GRID) -> float:
    """Highest tile mean absolute difference across `grid` and a half-tile
    offset grid (so changes on tile corners/edges are not split below threshold),
    0..255. None -> 255."""
    if a is None:
        return 255.0
    diff = ImageChops.difference(a, b)
    if diff.mode != "L":
        diff = diff.convert("L")
    w, h = diff.size
    cols, rows = grid
    tw, th = w // cols, h // rows
    if tw <= 0 or th <= 0:
        return float(ImageStat.Stat(diff).mean[0])
    raw = diff.tobytes()
    best = _grid_max_diff(raw, w, h, cols, rows, tw, th, 0, 0)
    ox, oy = tw // 2, th // 2
    if ox > 0 or oy > 0:
        shifted = _grid_max_diff(raw, w, h, cols, rows, tw, th, ox, oy)
        if shifted > best:
            best = shifted
    return best


class ChangeGate:
    """Keep a frame when a localized change exceeds `threshold` since the last
    changed frame, or when `heartbeat_s` has passed so the model never works
    from a stale view."""

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0):
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self.last_thumb: Image.Image | None = None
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
            self.last_thumb = th
            self.last_kept_t = t
        return keep, changed, score
