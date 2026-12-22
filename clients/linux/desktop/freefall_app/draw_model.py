"""Drawings on screen: exact port of Draw.swift, DrawGeometry.swift, DrawOverlay.swift."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from PyQt6.QtCore import QPointF, QRectF
from PyQt6.QtGui import QColor, QPainterPath

from .theme import Palette, hex_color


NAMED_COLORS: dict[str, int] = {
    "red": 0xFF3B30,
    "orange": 0xFF6233,
    "yellow": 0xF2A600,
    "green": 0x1FA971,
    "mint": 0x00C7BE,
    "teal": 0x30B0C7,
    "cyan": 0x32ADE6,
    "blue": 0x5E9BFF,
    "indigo": 0x5856D6,
    "purple": 0xAF52DE,
    "pink": 0xE3365A,
    "brown": 0xA2845E,
    "gray": 0x8C919C,
    "white": 0xFFFFFF,
    "black": 0x15171C,
}


def parse_draw_color(spec_color: str | None) -> QColor:
    if not spec_color:
        return Palette.canopy.qcolor()
    s = spec_color.strip().lower()
    if s in NAMED_COLORS:
        return hex_color(NAMED_COLORS[s])
    if s.startswith("#"):
        h = s[1:]
        try:
            if len(h) == 6:
                return hex_color(int(h, 16))
            if len(h) == 8:
                rgb = int(h[:6], 16)
                a = int(h[6:], 16) / 255.0
                return hex_color(rgb, a)
        except ValueError:
            pass
    return Palette.canopy.qcolor()


@dataclass
class DrawItem:
    id: str
    shape: str  # box, highlight, circle, ellipse, line, arrow, stroke, step, label, card, text, pen, marker, answer
    rect: QRectF
    points: list[tuple[float, float]] = field(default_factory=list)
    anchor: tuple[float, float] = (0.0, 0.0)
    text: str | None = None
    step: int | None = None
    name: str | None = None
    color_str: str | None = None
    keep: bool = False
    icon: str | None = None
    width: float | None = None
    straight: bool = False
    created: float = field(default_factory=time.monotonic)
    until: float = 0.0
    fade: float = 0.8
    draw_duration: float = 0.0

    def __post_init__(self) -> None:
        if self.until == 0.0:
            self.until = 1e12 if self.keep else (self.created + 6.0)

    @property
    def color(self) -> QColor:
        return parse_draw_color(self.color_str)

    @property
    def line_width(self) -> float:
        if self.width is not None:
            return float(self.width)
        if self.shape == "marker":
            return 16.0
        if self.shape in ("arrow", "stroke", "pen"):
            return 3.5
        return 3.0

    @property
    def is_card(self) -> bool:
        return self.shape in ("card", "answer")

    def opacity(self, t: float) -> float:
        if self.keep:
            return 1.0
        if self.fade <= 0:
            return 1.0 if t < self.until else 0.0
        return max(0.0, min(1.0, (self.until - t) / self.fade))

    def arrow_control(self) -> tuple[float, float] | None:
        if self.straight or len(self.points) < 2:
            return None
        a, b = self.points[0], self.points[-1]
        dx = b[0] - a[0]
        dy = b[1] - a[1]
        d = math.hypot(dx, dy)
        if d <= 1.0:
            return None
        nx, ny = -dy / d, dx / d
        if ny > 0 or (ny == 0 and nx > 0):
            nx, ny = -nx, -ny
        bend = min(d * 0.2, 80.0)
        return ((a[0] + b[0]) / 2.0 + nx * bend, (a[1] + b[1]) / 2.0 + ny * bend)

    def build_path(self) -> QPainterPath | None:
        p = QPainterPath()
        if self.shape in ("box", "highlight"):
            r = min(8.0, min(self.rect.width(), self.rect.height()) / 3.0)
            p.addRoundedRect(self.rect, r, r)
            return p
        if self.shape in ("circle", "ellipse"):
            p.addEllipse(self.rect)
            return p
        if self.shape == "line" and len(self.points) >= 2:
            p.moveTo(self.points[0][0], self.points[0][1])
            p.lineTo(self.points[-1][0], self.points[-1][1])
            return p
        if self.shape == "arrow" and len(self.points) >= 2:
            a, b = self.points[0], self.points[-1]
            p.moveTo(a[0], a[1])
            ctrl = self.arrow_control()
            if ctrl is not None:
                p.quadTo(ctrl[0], ctrl[1], b[0], b[1])
            else:
                p.lineTo(b[0], b[1])
            return p
        if self.shape in ("stroke", "pen", "marker") and len(self.points) >= 2:
            p.moveTo(self.points[0][0], self.points[0][1])
            for i in range(1, len(self.points)):
                prev = self.points[i - 1]
                cur = self.points[i]
                mid_x = (prev[0] + cur[0]) / 2.0
                mid_y = (prev[1] + cur[1]) / 2.0
                p.quadTo(prev[0], prev[1], mid_x, mid_y)
            p.lineTo(self.points[-1][0], self.points[-1][1])
            return p
        return None


class DrawingStore:
    def __init__(self) -> None:
        self.items: list[DrawItem] = []
        self.now: float = time.monotonic()
        self.hover: str | None = None
        self.paused: bool = False
        self.card_frames: dict[str, QRectF] = {}

    def add(self, item: DrawItem) -> None:
        if self.paused:
            return
        if len(self.items) >= 24:
            # Evict oldest non-kept item first
            idx = next((i for i, it in enumerate(self.items) if not it.keep), 0)
            gone = self.items.pop(idx)
            self.card_frames.pop(gone.id, None)
        self.items.append(item)
        self.now = time.monotonic()

    def erase_name(self, name: str) -> bool:
        for i, it in enumerate(self.items):
            if it.name == name:
                self.items.pop(i)
                self.card_frames.pop(it.id, None)
                return True
        return False

    def clear(self) -> None:
        self.items.clear()
        self.card_frames.clear()
        self.hover = None

    def dismiss(self, item_id: str) -> None:
        self.items = [it for it in self.items if it.id != item_id]
        self.card_frames.pop(item_id, None)
        if self.hover == item_id:
            self.hover = None

    def tick(self, t: float) -> None:
        self.now = t
        if not self.items:
            return
        self.items = [it for it in self.items if it.keep or it.until >= t]
        live_ids = {it.id for it in self.items}
        self.card_frames = {k: v for k, v in self.card_frames.items() if k in live_ids}
        if self.hover and self.hover not in live_ids:
            self.hover = None

    @staticmethod
    def close_rect(it: DrawItem) -> QRectF:
        if it.shape in ("arrow", "line") and it.points:
            cx, cy = it.points[0]
        elif it.shape in ("step", "label", "text"):
            cx, cy = it.anchor[0] + 14, it.anchor[1] - 14
        else:
            cx, cy = it.rect.right(), it.rect.top()
        return QRectF(cx - 9, cy - 9, 18, 18)

    def hit_test(self, x: float, y: float) -> tuple[str, str] | None:
        """Return ('close'|'card'|'shape', item_id) or None."""
        pt = QPointF(x, y)
        if self.hover:
            for it in self.items:
                if it.id == self.hover and not it.is_card:
                    if self.close_rect(it).adjusted(-3, -3, 3, 3).contains(pt):
                        return ("close", it.id)
        for it in reversed(self.items):
            if it.opacity(self.now) <= 0.3:
                continue
            if it.is_card:
                cf = self.card_frames.get(it.id)
                if cf and cf.contains(pt):
                    return ("card", it.id)
            else:
                if self.close_rect(it).adjusted(-3, -3, 3, 3).contains(pt):
                    return ("close", it.id)
                if it.shape in ("box", "highlight", "circle", "ellipse"):
                    outer = it.rect.adjusted(-6, -6, 6, 6)
                    inner = it.rect.adjusted(6, 6, -6, -6)
                    if outer.contains(pt) and not inner.contains(pt):
                        return ("shape", it.id)
        return None
