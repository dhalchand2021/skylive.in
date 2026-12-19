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


def _window_starts(size: int, win: int, step: int) -> list[int]:
    """Fixed-size window starts covering [0, size) at `step`, anchoring a final
    window at `size - win` when `size` does not divide cleanly."""
    if step <= 0 or size <= win:
        return [0]
    starts = list(range(0, size - win + 1, step))
    if starts[-1] < size - win:
        starts.append(size - win)
    return starts


def max_tile_diff_score(a: Image.Image | None, b: Image.Image, grid: tuple[int, int] = TILE_GRID) -> float:
    """Highest mean absolute difference over fixed-size tiles covering `grid`
    at half-tile stride on both axes (primary grid plus x-shifted, y-shifted,
    and diagonally shifted grids, so changes on corners and edge midpoints are
    never split or diluted), 0..255. None -> 255."""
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
    sx = max(1, tw // 2)
    sy = max(1, th // 2)
    xs = _window_starts(w, tw, sx)
    ys = _window_starts(h, th, sy)
    area = tw * th
    # When tile height is even and bands tile the frame cleanly (including the
    # default 96x60 / 12x10 -> 8x6 tiles at stride 4x3), sum each tw x (th // 2)
    # band once and add adjacent bands for each window.
    if th % 2 == 0 and h % sy == 0:
        bands = [
            [sum(sum(raw[i : i + tw]) for i in range(y * w + x, (y + sy) * w + x, w)) for x in xs]
            for y in range(0, h, sy)
        ]
        best = max(a_s + b_s for j in range(len(bands) - 1) for a_s, b_s in zip(bands[j], bands[j + 1], strict=True))
        return best / area
    best = 0
    for y0 in ys:
        y1 = y0 + th
        for x0 in xs:
            total = sum(sum(raw[i : i + tw]) for i in range(y0 * w + x0, y1 * w + x0, w))
            if total > best:
                best = total
    return best / area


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
