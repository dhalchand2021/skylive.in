"""Reusable styled widgets matching Components.swift."""

from __future__ import annotations

import math
import time
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from .overlay_window import build_drop_path
from .theme import BuddyState, Gradient, Palette, Radius, Typography, is_dark_mode


def format_duration(s: float) -> str:
    if s < 10:
        return f"{s:.1f} s"
    if s < 60:
        return f"{s:.0f} s"
    if s < 3600:
        return f"{s / 60:.0f} min"
    return f"{s / 3600:.0f} h"


class DropMark(QWidget):
    """The Drop as a brand mark (16pt or 28pt)."""

    def __init__(self, size: int = 16, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._size = float(size)
        self.setFixedSize(size, size)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = is_dark_mode()
        drop = build_drop_path(self._size)
        grad = Gradient.body(BuddyState.IDLE, 0, 0, self._size, self._size, dark)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawPath(drop)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, int(255 * 0.9)), 1.0))
        p.drawPath(drop)


class Keycap(QLabel):
    def __init__(self, text: str, lit: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._lit = lit
        self.setFont(Typography.mono())
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedHeight(20)
        self._apply_style()

    def _apply_style(self) -> None:
        dark = is_dark_mode()
        border = Palette.canopy.css(dark) if self._lit else Palette.hairlineStrong.css(dark)
        bw = "1.5px" if self._lit else "1px"
        self.setStyleSheet(
            f"QLabel {{ color: {Palette.ink2.css(dark)}; background: {Palette.surface.css(dark)}; "
            f"border: {bw} solid {border}; border-radius: 5px; padding: 0px 6px; }}"
        )


INPUT_MODES: list[tuple[str, str, str]] = [
    ("dry-run", "Dry-run", "Preview only. Select Drive to open apps, click or type."),
    ("background", "Background", "Uses accessible buttons and text fields without moving your pointer."),
    ("drive", "Drive", "Uses your real mouse and keyboard. Move to take over."),
    ("guide", "Guide", "Explains, points and draws. You do the clicking; it never acts."),
]


class ModeSegments(QWidget):
    """Dry-run | Background | Drive | Guide segmented control."""

    modeChanged = pyqtSignal(str)

    def __init__(self, mode: str = "background", drive_allowed: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode = mode
        self._drive_allowed = drive_allowed
        self._buttons: dict[str, QPushButton] = {}
        self.setFixedHeight(38)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(2)
        for key, title, note in INPUT_MODES:
            btn = QPushButton(title, self)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFixedHeight(30)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setToolTip(note)
            btn.clicked.connect(lambda _=False, k=key: self._select(k))
            lay.addWidget(btn)
            self._buttons[key] = btn
        self._refresh()

    def set_mode(self, mode: str, drive_allowed: bool | None = None) -> None:
        self._mode = mode
        if drive_allowed is not None:
            self._drive_allowed = drive_allowed
        self._refresh()

    def _select(self, key: str) -> None:
        if key == "drive" and not self._drive_allowed:
            return
        if key != self._mode:
            self._mode = key
            self._refresh()
            self.modeChanged.emit(key)

    def _refresh(self) -> None:
        dark = is_dark_mode()
        self.setStyleSheet(
            "ModeSegments { background: rgba(12,12,14,135); border-radius: 11px; }"
            if dark
            else "ModeSegments {background: #e4e8ef; border-radius: 11px;}"
        )
        for key, _title, note in INPUT_MODES:
            btn = self._buttons[key]
            disabled = key == "drive" and not self._drive_allowed
            active = key == self._mode
            btn.setToolTip("Turn on Allow Drive mode in Settings first" if disabled else note)
            fg = Palette.ink3.css(dark) if disabled else Palette.ink.css(dark)
            bg = Palette.surface.css(dark) if active else "transparent"
            if dark and not disabled:
                fg = "#ffb398" if active else "#e4e4e6"
                bg = "rgba(180,86,57,105)" if active else "transparent"
            weight = "600" if active else "400"
            btn.setStyleSheet(
                f"QPushButton {{ color: {fg}; background: {bg}; border: none; "
                f"border-radius: {Radius.segment}px; font-weight: {weight}; font-size: 12px; }}"
            )


class StepGlyph(QWidget):
    """16pt status glyph for a step or task."""

    def __init__(self, status: str = "done", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._status = status
        self.setFixedSize(16, 16)

    def set_status(self, status: str) -> None:
        self._status = status
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = is_dark_mode()
        s = self._status
        if s == "done":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(Palette.canopySoft.qcolor(dark))
            p.drawEllipse(QRectF(0, 0, 16, 16))
            p.setPen(
                QPen(
                    Palette.canopy.qcolor(dark),
                    1.6,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin,
                )
            )
            p.drawLine(QPointF(4.6, 8.2), QPointF(7.0, 10.6))
            p.drawLine(QPointF(7.0, 10.6), QPointF(11.4, 5.6))
        elif s == "active":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(Palette.canopySoft.qcolor(dark))
            p.drawEllipse(QRectF(0, 0, 16, 16))
            c = Palette.canopy.qcolor(dark)
            c.setAlphaF(0.5 + 0.5 * math.cos(time.monotonic() * 4.0))
            p.setBrush(c)
            p.drawEllipse(QPointF(8.0, 8.0), 3.0, 3.0)
        elif s == "waiting":
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(Palette.hold.qcolor(dark), 2.0))
            p.drawEllipse(QRectF(2.5, 2.5, 11, 11))
        elif s == "todo":
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(Palette.ink3.qcolor(dark), 1.0))
            p.drawEllipse(QRectF(2.0, 2.0, 12, 12))
        else:  # failed
            c = Palette.cutaway.qcolor(dark)
            bg = QColor(c)
            bg.setAlphaF(0.14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            p.drawEllipse(QRectF(0, 0, 16, 16))
            p.setPen(QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(5.2, 5.2), QPointF(10.8, 10.8))
            p.drawLine(QPointF(10.8, 5.2), QPointF(5.2, 10.8))


class CanopySwitch(QPushButton):
    """32x19 Canopy-tinted toggle switch."""

    toggledValue = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(32, 19)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(lambda: self.toggledValue.emit(self.isChecked()))

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = is_dark_mode()
        on = self.isChecked()
        track_col = Palette.canopy.qcolor(dark) if on else Palette.ink.qcolor(dark)
        if not on:
            track_col.setAlphaF(0.14)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track_col)
        p.drawRoundedRect(QRectF(0, 0, 32, 19), 9.5, 9.5)

        knob_x = 14.0 if on else 1.0
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawEllipse(QRectF(knob_x, 1.5, 17, 17))
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QRectF(knob_x, 1.0, 17, 17))


def primary_button(text: str, parent: QWidget | None = None) -> QPushButton:
    btn = QPushButton(text, parent)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFixedHeight(28)
    btn.setStyleSheet(
        f"QPushButton {{ color: white; font-size: 12.5px; font-weight: 600; "
        f"padding: 0 12px; border: none; border-radius: {Radius.button}px; "
        f"background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FF8F61, stop:1 #FF6233); }}"
        f"QPushButton:pressed {{ background: #E34A1C; }}"
        f"QPushButton:disabled {{ opacity: 0.45; }}"
    )
    return btn


def secondary_button(text: str, parent: QWidget | None = None) -> QPushButton:
    dark = is_dark_mode()
    btn = QPushButton(text, parent)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFixedHeight(28)
    btn.setStyleSheet(
        f"QPushButton {{ color: {Palette.ink.css(dark)}; background: {Palette.surface.css(dark)}; "
        f"font-size: 12.5px; font-weight: 500; padding: 0 12px; "
        f"border: 1px solid {Palette.hairlineStrong.css(dark)}; border-radius: {Radius.button}px; }}"
        f"QPushButton:hover {{ background: {Palette.surfaceSunken.css(dark)}; }}"
    )
    return btn


def link_button(text: str, color: str | None = None, parent: QWidget | None = None) -> QPushButton:
    dark = is_dark_mode()
    fg = color or Palette.ink2.css(dark)
    btn = QPushButton(text, parent)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFlat(True)
    btn.setStyleSheet(
        f"QPushButton {{ color: {fg}; background: transparent; border: none; font-size: 12px; padding: 2px 4px; }}"
        f"QPushButton:hover {{ color: {Palette.ink.css(dark)}; }}"
    )
    return btn
