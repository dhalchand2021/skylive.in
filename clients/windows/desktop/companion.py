"""A draggable, non-activating companion and click-through guidance marks."""

import ctypes
import math
from ctypes import wintypes

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from .theme import Theme, font


def exclude_window(widget):
    # Keep Freefall's own UI out of Windows Graphics Capture on supported builds.
    exclude = ctypes.windll.user32.SetWindowDisplayAffinity
    exclude.argtypes = [wintypes.HWND, wintypes.DWORD]
    exclude(int(widget.winId()), 0x11)


def portrait(painter: QPainter, state: str = "Ready", phase: float = 0, level: float = 0) -> None:
    """Draw the droplet in an 80 by 80 logical point viewport."""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(40, 40)
    paused = state in ("Paused", "Waiting for you")
    failed = state in ("Failed", "Stopped")
    palette = (
        ("#ffce67", "#ffae16", "#dc8e06")
        if paused
        else ("#ff7792", "#ff5577", "#e3365a")
        if failed
        else ("#ff8f61", "#ff7246", "#e34a1c")
    )
    glow = QRadialGradient(3, 9, 34)
    shade = QColor(palette[1])
    shade.setAlpha(92)
    glow.setColorAt(0, shade)
    shade.setAlpha(0)
    glow.setColorAt(1, shade)
    painter.setPen(Qt.NoPen)
    painter.setBrush(glow)
    if state != "Icon":
        painter.drawEllipse(QPointF(3, 9), 34, 34)
    if state == "Listening":
        painter.setBrush(Qt.NoBrush)
        for i in (0, 1):
            radius = 23 + 8 * i + 5 * level + 1.5 * math.sin(phase)
            shade.setAlpha(155 - 78 * i)
            painter.setPen(QPen(shade, 3.7))
            painter.drawEllipse(QPointF(), radius, radius)
    path = QPainterPath(QPointF(-17.5, -17.5))
    path.lineTo(7, -10.5)
    path.cubicTo(13, -9, 18, -3.5, 17.5, 4)
    path.cubicTo(17, 16, 3, 22, -6, 14)
    path.cubicTo(-9, 11.5, -10, 9, -11, 5)
    path.closeSubpath()
    gradient = QLinearGradient(-14, -17, 16, 21)
    for i, color in enumerate(palette):
        gradient.setColorAt(i / 2, QColor(color))
    painter.setBrush(gradient)
    painter.setPen(QPen(QColor("#fffafa"), 2.5))
    painter.drawPath(path)
    painter.save()
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(255, 255, 255, 92))
    painter.translate(-3, -2)
    painter.rotate(-45)
    painter.drawEllipse(QPointF(), 7.5, 4.5)
    painter.restore()
    painter.setPen(QPen(QColor("white"), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if paused:
        for x in (0, 7):
            painter.drawLine(x, -1, x, 7)
    elif failed:
        painter.drawLine(3, -2, 3, 4)
        painter.drawPoint(3, 8)
    elif state == "Finished":
        painter.drawPolyline([QPointF(-2, 4), QPointF(2, 8), QPointF(8, -1)])
    elif state in ("Thinking", "Transcribing"):
        painter.setClipPath(path)
        x = (phase * 7) % 60 - 30
        shine = QLinearGradient(x, 0, x + 11, 5)
        for at, alpha in [(0, 0), (0.5, 170), (1, 0)]:
            shine.setColorAt(at, QColor(255, 255, 255, alpha))
        painter.fillPath(path, shine)
    painter.restore()


def avatar():
    pixmap = QPixmap(160, 160)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.translate(-65, -65)
    painter.scale(3.625, 3.625)
    portrait(painter, "Icon")
    painter.end()
    return pixmap


def logical_point(x, y):
    for screen in QGuiApplication.screens():
        origin = screen.geometry().topLeft()
        ratio = screen.devicePixelRatio()
        point = origin + QPoint(round((x - origin.x()) / ratio), round((y - origin.y()) / ratio))
        if screen.geometry().contains(point):
            return point
    return None


class Companion(QWidget):
    clicked = Signal()
    stop_requested = Signal()
    menu_requested = Signal(QPoint)

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(196, 110)
        self.theme = Theme(False)
        self.status = "Ready"
        self.level = 0
        self.stop_rect = QRectF()
        self.reset = QTimer(self)
        self.reset.setSingleShot(True)
        self.reset.timeout.connect(lambda: self.set_status("Ready"))
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName("Freefall companion")
        self.setToolTip("Click to show Freefall · Drag to move · Right-click for controls")
        self.home = QGuiApplication.primaryScreen().availableGeometry().bottomRight() - QPoint(210, 136)
        self.move(self.home)
        self.phase = 0
        self.active = False
        self.drag = None
        self.flight = QPropertyAnimation(self, b"pos", self)
        self.flight.setDuration(370)
        self.flight.setEasingCurve(QEasingCurve.OutCubic)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)

        exclude_window(self)

    def set_passive(self, passive: bool) -> None:
        """Pass Drive clicks through to the target even during a flight."""
        if bool(self.windowFlags() & Qt.WindowTransparentForInput) == passive:
            return
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowTransparentForInput, passive)
        # Qt may recreate the native handle when changing window flags.
        exclude_window(self)
        self.setVisible(visible)

    def set_status(self, status: str) -> None:
        self.status = status
        self.reset.stop()
        if status in ("Finished", "Failed", "Stopped"):
            self.reset.start(3500)
        if status in ("Listening", "Thinking", "Transcribing"):
            self.timer.start(50)
        else:
            self.timer.stop()
        self.update()

    def anchor(self) -> QPoint:
        return self.mapToGlobal(QPoint(self.width() // 2, 72))

    def tick(self):
        self.phase += 0.25
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.translate(58, 0)
        portrait(painter, self.status, self.phase, self.level)
        painter.resetTransform()
        self.stop_rect = QRectF()
        if self.status not in ("Ready", "Waiting for you"):
            t = self.theme
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setFont(font(12, True))
            label = "Done" if self.status == "Finished" else self.status
            label = painter.fontMetrics().elidedText(label, Qt.ElideRight, 130)
            can_stop = self.active and not (self.windowFlags() & Qt.WindowTransparentForInput)
            width = painter.fontMetrics().horizontalAdvance(label) + (59 if can_stop else 36)
            x = (self.width() - width) / 2
            painter.setBrush(QColor(t.surface))
            painter.setPen(QPen(QColor(t.edge), 0.7))
            painter.drawRoundedRect(QRectF(x, 78, width, 26), 13, 13)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(t.status(self.status)))
            painter.drawEllipse(QPointF(x + 13, 91), 3, 3)
            painter.setPen(QColor(t.ink))
            painter.drawText(QRectF(x + 23, 78, width - 23, 26), Qt.AlignVCenter | Qt.AlignLeft, label)
            if can_stop:
                self.stop_rect = QRectF(x + width - 22, 82, 18, 18)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(t.edge))
                painter.drawEllipse(self.stop_rect)
                painter.setBrush(QColor(t.ink))
                painter.drawRoundedRect(self.stop_rect.adjusted(5.5, 5.5, -5.5, -5.5), 1.5, 1.5)
        painter.end()

    def fly(self, destination):
        if self.drag is not None:
            return
        self.flight.stop()
        self.flight.setStartValue(self.pos())
        self.flight.setEndValue(destination)
        self.flight.start()

    def point(self, point):
        screen = QGuiApplication.screenAt(point)
        if screen:
            bounds = screen.availableGeometry()
            origin = point - QPoint(80, 22)
            if origin.x() + 116 > bounds.right():
                origin.setX(point.x() - 120)
            x = max(bounds.left() - 58, min(origin.x(), bounds.right() - 138))
            y = max(bounds.top() - 16, min(origin.y(), bounds.bottom() - 110))
            self.fly(QPoint(x, y))

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.menu_requested.emit(event.globalPosition().toPoint())
        elif event.button() == Qt.LeftButton:
            if self.active and self.stop_rect.contains(event.position()):
                self.stop_requested.emit()
                return
            self.flight.stop()
            self.drag = event.globalPosition().toPoint(), self.pos()

    def mouseMoveEvent(self, event):
        if self.drag:
            start, base = self.drag
            self.move(base + event.globalPosition().toPoint() - start)

    def mouseReleaseEvent(self, event):
        if self.drag:
            start, _ = self.drag
            self.drag = None
            if (event.globalPosition().toPoint() - start).manhattanLength() < 5:
                self.clicked.emit()
            else:
                self.home = self.pos()


class Mark(QWidget):
    def __init__(self, screen):
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        super().__init__(None, flags | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setGeometry(screen.geometry())
        self.marks = []
        self.expiry = QTimer(self)
        self.expiry.setSingleShot(True)
        self.expiry.timeout.connect(self.clear)
        exclude_window(self)

    def add(self, kind, start, end):
        self.marks = self.marks[-11:] + [(kind, start - self.pos(), end - self.pos())]
        self.show()
        self.update()
        self.expiry.start(4200 if kind != "point" else 1400)

    def clear(self):
        self.marks.clear()
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        for kind, a, b in self.marks:
            for color, width in [("#ffffff", 6), ("#ff6233", 3)]:
                painter.setPen(QPen(QColor(color), width, Qt.SolidLine, Qt.RoundCap))
                if kind == "arrow":
                    painter.drawLine(a, b)
                    angle = math.atan2(a.y() - b.y(), a.x() - b.x())
                    for offset in (-0.5, 0.5):
                        delta = QPointF(math.cos(angle + offset), math.sin(angle + offset)) * 16
                        painter.drawLine(QPointF(b), QPointF(b) + delta)
                elif kind == "highlight":
                    painter.drawRoundedRect(QRectF(a, b).normalized(), 6, 6)
                else:
                    radius = max(12, abs(b.x() - a.x()))
                    painter.drawEllipse(a, radius, radius)
        painter.end()
