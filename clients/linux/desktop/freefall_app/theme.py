"""Freefall design tokens. Exact port of Theme.swift and OnboardingStyle.swift."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPalette
from PyQt6.QtWidgets import QApplication


def is_dark_mode() -> bool:
    """Detect whether the desktop/Qt palette is dark."""
    app = QApplication.instance()
    if app is None:
        return False
    pal = app.palette()
    bg = pal.color(QPalette.ColorRole.Window)
    return bg.lightnessF() < 0.5


def hex_color(hex_val: int, alpha: float = 1.0) -> QColor:
    r = (hex_val >> 16) & 0xFF
    g = (hex_val >> 8) & 0xFF
    b = hex_val & 0xFF
    c = QColor(r, g, b)
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


@dataclass(frozen=True)
class ColorPair:
    light: int
    dark: int
    la: float = 1.0
    da: float = 1.0

    def qcolor(self, dark: bool | None = None) -> QColor:
        use_dark = is_dark_mode() if dark is None else dark
        return hex_color(self.dark if use_dark else self.light, self.da if use_dark else self.la)

    def css(self, dark: bool | None = None) -> str:
        c = self.qcolor(dark)
        if c.alpha() < 255:
            return f"rgba({c.red()}, {c.green()}, {c.blue()}, {c.alphaF():.3f})"
        return f"#{c.red():02x}{c.green():02x}{c.blue():02x}"


class BuddyState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    WORKING = "working"
    WAITING = "waiting"
    PAUSED = "paused"
    ERROR = "error"
    DONE = "done"

    @classmethod
    def from_label(cls, label: str) -> BuddyState:
        mapping = {
            "Listening": cls.LISTENING,
            "Thinking": cls.THINKING,
            "Working": cls.WORKING,
            "Paused": cls.PAUSED,
            "Waiting for you": cls.WAITING,
        }
        return mapping.get(label, cls.IDLE)

    @property
    def word(self) -> str:
        return {
            BuddyState.IDLE: "",
            BuddyState.LISTENING: "Listening",
            BuddyState.THINKING: "Thinking",
            BuddyState.WORKING: "Working",
            BuddyState.WAITING: "Waiting for you",
            BuddyState.PAUSED: "Paused",
            BuddyState.ERROR: "Error",
            BuddyState.DONE: "Done",
        }[self]

    @property
    def uses_canopy(self) -> bool:
        return self not in (BuddyState.WAITING, BuddyState.PAUSED, BuddyState.ERROR)

    def dot_color(self, dark: bool | None = None) -> QColor:
        if self in (BuddyState.WAITING, BuddyState.PAUSED):
            return Palette.hold.qcolor(dark)
        if self == BuddyState.ERROR:
            return Palette.cutaway.qcolor(dark)
        if self == BuddyState.DONE:
            return Palette.landed.qcolor(dark)
        return Palette.canopy.qcolor(dark)


class Palette:
    canopy = ColorPair(0xFF6233, 0xFF7246)
    canopyHi = ColorPair(0xFF8F61, 0xFF9C73)
    canopyDeep = ColorPair(0xE34A1C, 0xF0582B)
    canopySoft = ColorPair(0xFF6233, 0xFF7246, la=0.12, da=0.16)
    sky = ColorPair(0x5E9BFF, 0x7EAFFF)
    hold = ColorPair(0xF2A600, 0xFFBB2E)
    holdDeep = ColorPair(0xD48A00, 0xE8A010)
    cutaway = ColorPair(0xE3365A, 0xFF5577)
    landed = ColorPair(0x1FA971, 0x38C98B)
    ink = ColorPair(0x15171C, 0xF3F4F7)
    ink2 = ColorPair(0x5A606C, 0xA4A9B5)
    ink3 = ColorPair(0x8C919C, 0x6D7380)
    hairline = ColorPair(0x15171C, 0xFFFFFF, la=0.10, da=0.09)
    hairlineStrong = ColorPair(0x15171C, 0xFFFFFF, la=0.16, da=0.16)
    surface = ColorPair(0xFFFFFF, 0x1D1F26)
    surfaceSunken = ColorPair(0xF2F3F5, 0x15171C)
    materialTint = ColorPair(0xFFFFFF, 0x1E2028, la=0.84, da=0.86)
    stratos = hex_color(0x0E1222)


class Gradient:
    @staticmethod
    def colors_for(s: BuddyState, dark: bool | None = None) -> list[QColor]:
        if s in (BuddyState.WAITING, BuddyState.PAUSED):
            c0 = Palette.hold.qcolor(dark)
            c0.setAlphaF(0.85)
            return [c0, Palette.hold.qcolor(dark), Palette.holdDeep.qcolor(dark)]
        if s == BuddyState.ERROR:
            c0 = Palette.cutaway.qcolor(dark)
            c0.setAlphaF(0.85)
            return [c0, Palette.cutaway.qcolor(dark), Palette.cutaway.qcolor(dark)]
        return [
            Palette.canopyHi.qcolor(dark),
            Palette.canopy.qcolor(dark),
            Palette.canopyDeep.qcolor(dark),
        ]

    @staticmethod
    def body(s: BuddyState, x0: float, y0: float, x1: float, y1: float, dark: bool | None = None) -> QLinearGradient:
        grad = QLinearGradient(x0, y0, x1, y1)
        cols = Gradient.colors_for(s, dark)
        grad.setColorAt(0.0, cols[0])
        grad.setColorAt(0.5, cols[1])
        grad.setColorAt(1.0, cols[2])
        return grad


class Typography:
    @staticmethod
    def font(size: float, weight: QFont.Weight = QFont.Weight.Normal, mono: bool = False) -> QFont:
        f = QFont("Monospace" if mono else "Sans Serif")
        if mono:
            f.setStyleHint(QFont.StyleHint.Monospace)
        else:
            f.setStyleHint(QFont.StyleHint.SansSerif)
        f.setPointSizeF(size * 0.78)  # macOS pt -> X11 96dpi point scale
        f.setWeight(weight)
        return f

    @classmethod
    def display(cls) -> QFont:
        return cls.font(26, QFont.Weight.DemiBold)

    @classmethod
    def title(cls) -> QFont:
        return cls.font(15, QFont.Weight.DemiBold)

    @classmethod
    def headline(cls) -> QFont:
        return cls.font(13, QFont.Weight.DemiBold)

    @classmethod
    def body(cls) -> QFont:
        return cls.font(13, QFont.Weight.Normal)

    @classmethod
    def bubble(cls) -> QFont:
        return cls.font(13.5, QFont.Weight.Medium)

    @classmethod
    def label(cls) -> QFont:
        return cls.font(12, QFont.Weight.DemiBold)

    @classmethod
    def callout(cls) -> QFont:
        return cls.font(12, QFont.Weight.Normal)

    @classmethod
    def caption(cls) -> QFont:
        return cls.font(11, QFont.Weight.Medium)

    @classmethod
    def mono(cls) -> QFont:
        return cls.font(11, QFont.Weight.Normal, mono=True)

    @classmethod
    def mono_strong(cls) -> QFont:
        return cls.font(11, QFont.Weight.DemiBold, mono=True)


class Radius:
    bubble = 14
    popover = 14
    window = 12
    card = 10
    field = 8
    button = 7
    segment = 7
    keycap = 8


class Space:
    s4 = 4
    s6 = 6
    s8 = 8
    s12 = 12
    s16 = 16
    s20 = 20
    s24 = 24
    s32 = 32
    popoverPadding = 14


class Duration:
    micro = 0.12
    fast = 0.18
    base = 0.24
    slow = 0.40


class BuddySpeed(str, Enum):
    SLOW = "slow"
    NORMAL = "normal"
    FAST = "fast"

    @property
    def factor(self) -> float:
        if self == BuddySpeed.SLOW:
            return 0.65
        if self == BuddySpeed.FAST:
            return 1.6
        return 1.0


class BuddyConfig:
    size = 28.0
    tip = (3.0, 3.0)
    tipToCenter = (13.0, 13.0)
    restOffset = (24.0, 20.0)
    breathPeriod = 3.6
    speed = BuddySpeed.NORMAL
    trailSamples = 12
    trailStep = 0.022
    maxTilt = 40.0
    pillGap = 22.0

    @classmethod
    def flight_duration(cls, d: float) -> float:
        return min(max(d / 900.0, 0.55), 1.2) / cls.speed.factor

    @staticmethod
    def arc_lift(d: float) -> float:
        return min(d * 0.22, 110.0)


class OB:
    """Onboarding palette (OnboardingStyle.swift)."""

    ink = ColorPair(0x15171C, 0xF3F4F7)
    ink2 = ColorPair(0x50555F, 0xB4B9C4)
    surface = ColorPair(0xFFFFFF, 0x17191F)
    card = ColorPair(0xF6F7F9, 0x22252D)
    cardOn = ColorPair(0xFFF3EE, 0x3A2620)
    action = ColorPair(0xC93C12, 0xC93C12)
    actionText = ColorPair(0xFFFFFF, 0xFFFFFF)
    accentText = ColorPair(0xB33A10, 0xFF9A78)
    ok = ColorPair(0x137A50, 0x4FD39A)
    line = ColorPair(0xD5D8DE, 0x3A3E48)
    heroInk = ColorPair(0x15171C, 0xFFFFFF)

    skyLight = [0xA9C6F2, 0xD3DCEF, 0xF8D9C2, 0xF6BE9E]
    skyDark = [0x121A33, 0x1E2747, 0x3B2E4A, 0x5A3542]
