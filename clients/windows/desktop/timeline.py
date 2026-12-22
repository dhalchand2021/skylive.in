"""A five-row view of current work. The full activity log remains available on click."""

import time
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton

from .theme import Theme, font


@dataclass
class Step:
    text: str
    state: str = "done"
    duration: str = ""
    command: str = ""
    started: float = 0


class Timeline(QAbstractButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setGeometry(14, 197, 332, 170)
        self.setToolTip("Open full activity")
        self.setCursor(Qt.PointingHandCursor)
        self.theme = Theme(False)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.reset()

    def reset(self, title: str = "", steps: tuple[Step, ...] = ()) -> None:
        self.timer.stop()
        self.title = title
        self.steps = list(steps)
        self.started = self.elapsed = 0
        self.changed()

    def begin(self, title: str) -> None:
        self.reset(title)
        self.started = time.monotonic()
        self.timer.start(250)

    def finish(self, status: str) -> None:
        self.timer.stop()
        self.elapsed = int(time.monotonic() - self.started)
        for step in self.steps:
            if step.state == "active":
                step.state = "pending"
        if not self.steps:
            self.add(status, "error" if status == "Failed" else "done")
        self.changed()

    def add(self, text: str, state: str = "done", command: str = "") -> None:
        self.steps = self.steps[-4:] + [Step(text, state, command=command, started=time.monotonic())]
        self.changed()

    def result(self, command: str, ok: bool) -> None:
        for step in reversed(self.steps):
            if step.command == command and step.state == "active":
                step.state = "done" if ok else "error"
                step.duration = f"{time.monotonic() - step.started:.1f} s"
                self.changed()
                break

    def changed(self) -> None:
        self.setAccessibleName("Open activity for " + self.title)
        self.setAccessibleDescription("\n".join(s.text for s in self.steps))
        self.update()

    def paintEvent(self, event):
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(t.orange), 1) if self.hasFocus() else Qt.NoPen)
        p.setBrush(QColor(t.card))
        p.drawRoundedRect(QRectF(0, 0, 332, 170), 10, 10)

        def write(rect, text, color, face, align=Qt.AlignLeft):
            p.setPen(QColor(color))
            p.setFont(face)
            p.drawText(rect, Qt.AlignVCenter | align, p.fontMetrics().elidedText(text, Qt.ElideRight, rect.width()))

        # The idle Run button needs more room than Stop.
        right = 260 if self.parentWidget().active else 239
        write(QRect(10, 8, right - 60 if self.started else right - 10, 25), self.title, t.ink, font(13, True))
        if self.started:
            elapsed = int(time.monotonic() - self.started) if self.timer.isActive() else self.elapsed
            write(
                QRect(right - 50, 8, 50, 25),
                f"{elapsed // 60}:{elapsed % 60:02d}",
                t.secondary,
                font(11, mono=True),
                Qt.AlignRight,
            )
        if len(self.steps) > 1:
            p.setPen(QPen(QColor(t.edge), 1))
            p.drawLine(18, 52, 18, 52 + 24 * (len(self.steps) - 1))
        for i, step in enumerate(self.steps):
            y = 52 + 24 * i
            active = step.state == "active"
            error = step.state == "error"
            if step.state == "done" or error:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(t.tint))
                p.drawEllipse(QPointF(18, y), 8, 8)
                p.setPen(QPen(QColor(t.error if error else t.orange), 1.25, Qt.SolidLine, Qt.RoundCap))
                if error:
                    p.drawLine(16, y - 2, 20, y + 2)
                    p.drawLine(16, y + 2, 20, y - 2)
                else:
                    p.drawLine(15, y, 17, y + 3)
                    p.drawLine(17, y + 3, 21, y - 2)
            else:
                p.setBrush(QColor(t.card))
                p.setPen(QPen(QColor(t.hold if active else t.muted), 2 if active else 1))
                p.drawEllipse(QPointF(18, y), 6 if active else 6.5, 6 if active else 6.5)
            color = t.muted if step.state == "pending" else t.error if error else t.ink
            write(QRect(34, y - 12, 230 if step.duration else 286, 24), step.text, color, font(13, active))
            write(
                QRect(266, y - 12, 56, 24),
                step.duration,
                t.hold if active else t.muted,
                font(11, mono=True),
                Qt.AlignRight,
            )
        p.end()
