"""Floating confirmation for pending desktop actions."""

import math
import time

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QWidget,
)

from .companion import exclude_window


class _Countdown(QWidget):
    def __init__(self, ink, dark):
        super().__init__()
        self.setFixedSize(24, 24)
        self.ink = QColor(ink)
        self.track = QColor(ink)
        self.track.setAlphaF(0.12)
        self.amber = QColor("#ffbb2e" if dark else "#f2a600")
        self.fraction = 1.0
        self.seconds = 0
        font = QFont("Consolas")
        font.setPixelSize(12)
        font.setBold(True)
        self.setFont(font)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        circle = QRectF(1.1, 1.1, 21.8, 21.8)
        painter.setPen(QPen(self.track, 2.2))
        painter.drawEllipse(circle)
        painter.setPen(QPen(self.amber, 2.2, Qt.SolidLine, Qt.RoundCap))
        painter.drawArc(circle, 90 * 16, -round(360 * 16 * self.fraction))
        painter.setPen(self.ink)
        painter.drawText(self.rect(), Qt.AlignCenter, str(self.seconds))


class Confirmation(QDialog):
    """Show once below the companion. Expiry always cancels the pending action."""

    countdown = Signal(int)

    def __init__(self, text: str, anchor: QPoint, dark=False, seconds=60):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setWindowTitle("Confirm action")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAccessibleDescription("Select Now to approve. This request expires when the countdown ends.")
        self._seconds = max(0, seconds)
        self._deadline = time.monotonic() + self._seconds
        screen = QGuiApplication.screenAt(anchor) or QGuiApplication.primaryScreen()
        bounds = screen.availableGeometry()

        ink = "#f3f4f7" if dark else "#15171c"
        muted = "#a4a9b5" if dark else "#5a606c"
        accent = "#ff7246" if dark else "#ff6233"
        surface = "rgba(29,31,38,248)" if dark else "rgba(250,250,251,248)"
        rgb = "243,244,247" if dark else "21,23,28"
        self.setStyleSheet(f"""
            QFrame#pill {{ background: {surface}; border-radius: 17px; border: 1px solid rgba({rgb},22); }}
            QLabel, QPushButton, QPlainTextEdit {{
                background: transparent; color: {ink}; border: 0; font: 600 13px "Segoe UI";
            }}
            QLabel#expiry {{ color: {muted}; font-weight: 400; }}
            QFrame#divider {{ background: rgba({rgb},41); }}
            QPushButton {{ border-radius: 11px; padding: 0; }}
            QPushButton#now {{ color: {accent}; }}
            QPushButton#cancel, QPushButton:hover {{ background: rgba({rgb},18); }}
            QPushButton:focus {{ border: 1px solid {accent}; }}
            QPushButton#cancel:pressed, QPushButton:pressed {{ background: rgba({rgb},36); }}
        """)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(16, 10, 16, 22)
        pill = QFrame()
        pill.setObjectName("pill")
        outer.addWidget(pill)
        shadow = QGraphicsDropShadowEffect(pill)
        shadow.setBlurRadius(16 * screen.devicePixelRatio())
        shadow.setOffset(0, 6 * screen.devicePixelRatio())
        shadow.setColor(QColor(0, 0, 0, 80))
        pill.setGraphicsEffect(shadow)
        row = QHBoxLayout(pill)
        row.setContentsMargins(4, 4, 5, 4)
        row.setSpacing(8)
        self._ring = _Countdown(ink, dark)
        row.addWidget(self._ring)
        row.addWidget(self._summary(text, min(360, bounds.width() - 260), bounds.height() // 3))
        self._expiry = QLabel()
        self._expiry.setObjectName("expiry")
        self._expiry.setMinimumWidth(39)
        self._expiry.setToolTip("Time left to approve. Expiry cancels the action.")
        row.addWidget(self._expiry)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedSize(1, 18)
        row.addWidget(divider)
        for label, width, slot in (("Cancel", 59, self.reject), ("Now", 43, self._approve)):
            button = QPushButton(label)
            button.setObjectName(label.lower())
            button.setAutoDefault(False)
            button.setFixedSize(width, 22)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(slot)
            row.addWidget(button)

        self.setFocus()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._update_clock(self._seconds)
        self.setFixedSize(self.sizeHint())
        x = anchor.x() - self.width() // 2
        y = anchor.y() - outer.contentsMargins().top()
        if y + self.height() > bounds.bottom() + 1:
            y = anchor.y() - self.height() - 48
        self.move(max(bounds.left(), min(x, bounds.right() + 1 - self.width())), max(bounds.top(), y))
        exclude_window(self)
        self._timer.start(50)

    def _summary(self, text, width, height):
        label = QLabel(self)
        label.setTextFormat(Qt.PlainText)
        label.setText(text)
        label.setMinimumWidth(77)
        if label.sizeHint().width() <= width and label.sizeHint().height() <= 22:
            return label
        # Users must be able to inspect the whole action, even for long unbroken URLs.
        label.deleteLater()
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(text)
        details.setFixedSize(width, min(120, height))
        return details

    def _update_clock(self, remaining):
        seconds = math.ceil(remaining)
        if seconds != self._ring.seconds:
            self._ring.seconds = seconds
            self.countdown.emit(seconds)
        self._ring.fraction = remaining / self._seconds if self._seconds else 0
        self._ring.update()
        self._expiry.setText(f"in {self._ring.seconds} s")

    def _tick(self):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            self.reject()
        else:
            self._update_clock(remaining)

    def _approve(self):
        # A queued click can reach the event loop ahead of an overdue timer.
        if time.monotonic() < self._deadline:
            self.accept()
        else:
            self.reject()

    def done(self, result):
        if self._timer.isActive():
            self._timer.stop()
            super().done(result)
