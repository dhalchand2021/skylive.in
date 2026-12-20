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


TILE_GRID = (6, 4)  # worst-tile scoring over the 96x60 thumbnail: 16x15 px


class ChangeGate:
    """Keep a frame when it differs enough from the last kept frame, or when
    `heartbeat_s` has passed so the model never works from a stale view.

    `changed` answers a different question -- did the world react? -- and gets
    its own two answers, both public #2298: a baseline that only moves when the
    answer was yes (a heartbeat keep must not make slow change invisible) and
    the worst of a grid of tiles rather than the whole-frame mean (a 120x32
    button is 0.31 of the frame mean and reads as no change at all). The keep
    decision, its baseline and the frame's `diff` are exactly as before.
    """

    def __init__(self, threshold: float = 1.5, heartbeat_s: float = 2.0):
        self.threshold = threshold
        self.heartbeat_s = heartbeat_s
        self.last_thumb: Image.Image | None = None  # keep: the frame the model was last shown
        self.changed_thumb: Image.Image | None = None  # changed: the frame the world last reacted on
        self.last_kept_t: float | None = None

    def check(self, img: Image.Image, t: float) -> tuple[bool, bool, float]:
        """Return (keep, changed, score)."""
        th = thumbnail(img)
        score = diff_score(self.last_thumb, th)
        changed = self._worst_tile(th) >= self.threshold
        heartbeat = self.last_kept_t is None or (t - self.last_kept_t) >= self.heartbeat_s
        keep = score >= self.threshold or heartbeat
        if keep:
            self.last_thumb = th
            self.last_kept_t = t
        if changed:
            self.changed_thumb = th
        return keep, changed, score

    def _worst_tile(self, th: Image.Image) -> float:
        """The largest tile mean over `changed_thumb`, 0..255. With no baseline
        yet the first frame is a change (the `diff_score` None -> 255 rule)."""
        if self.changed_thumb is None:
            return 255.0
        d = ImageChops.difference(th, self.changed_thumb).convert("L")
        tiles = d.resize(TILE_GRID, Image.Resampling.BOX)  # BOX downscales to the per-tile mean
        return float(tiles.getextrema()[1])  # largest tile mean
