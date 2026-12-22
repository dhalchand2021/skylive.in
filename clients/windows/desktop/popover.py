"""Fixed-size Freefall popover. Qt scales logical coordinates for each display."""

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QButtonGroup, QGraphicsDropShadowEffect, QLabel, QLineEdit, QPushButton, QWidget

from .companion import avatar
from .theme import Theme, font
from .timeline import Timeline

MODES = {
    "dry-run": ("Dry-run", "Previews each step without clicking or typing."),
    "background": ("Background", "Works inside the target app. Your pointer stays put."),
    "drive": ("Drive", "Uses your mouse and keyboard. Press Esc twice to stop."),
    "guide": ("Guide", "Points out each step while you do the work."),
}


def icon(kind: str, color: str) -> QIcon:
    canvas = QPixmap(64, 64)
    canvas.fill(Qt.transparent)
    p = QPainter(canvas)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(4, 4)
    p.translate(8, 8)
    ink = QColor(color)
    p.setPen(QPen(ink, 1.1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    if kind == "mic":
        p.drawArc(QRectF(-3.7, -3.5, 7.4, 7.5), 180 * 16, 180 * 16)
        p.drawLine(-3.7, 0, -3.7, -1)
        p.drawLine(3.7, 0, 3.7, -1)
        p.drawLine(0, 4, 0, 6)
        p.drawLine(-2, 6, 2, 6)
        p.setPen(Qt.NoPen)
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(-2, -5.5, 4, 7.7), 2, 2)
    elif kind == "gear":
        p.drawEllipse(QPointF(), 2.1, 2.1)
        for _ in range(8):
            p.drawPolyline(
                [QPointF(-1.6, -4.6), QPointF(-1, -6.2), QPointF(1, -6.2), QPointF(1.6, -4.6), QPointF(2.13, -4.38)]
            )
            p.rotate(45)
    else:
        p.setPen(Qt.NoPen)
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(-6, -6, 12, 12), 2, 2)
    p.end()
    result = QIcon(canvas)
    result.addPixmap(canvas, QIcon.Disabled)
    return result


class Popover(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Freefall")
        self.setFixedSize(360, 381)
        self.setWindowIcon(QIcon(avatar()))
        self.theme = Theme(False)
        self.mode = "dry-run"
        self.dark = self.active = False

        def button(title, name, x, y, w, h):
            control = QPushButton(title, self)
            control.setGeometry(x, y, w, h)
            control.setObjectName(name)
            control.setCursor(Qt.PointingHandCursor)
            control.setFont(font(12, True))
            return control

        def label(text, x, y, w, h, size, bold=True):
            control = QLabel(text, self)
            control.setGeometry(x, y, w, h)
            control.setTextFormat(Qt.PlainText)
            control.setFont(font(size, bold))
            control.setAttribute(Qt.WA_TransparentForMouseEvents)
            return control

        self.brand = label("Freefall", 38, 12, 88, 24, 13)
        self.status = label("Ready", 130, 12, 184, 24, 11)
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.options = button("", "options", 321, 11, 26, 26)
        self.options.setAccessibleName("Settings and controls")
        self.options.setToolTip("Settings and controls")
        self.talk = button("", "mic", 19, 51, 30, 30)
        self.talk.setAccessibleName("Dictate")
        self.talk.setToolTip("Click to record, then click again to transcribe (Ctrl+Space)")
        self.editor = QLineEdit(self)
        self.editor.setGeometry(54, 49, 226, 34)
        self.editor.setFont(font())
        self.editor.setAccessibleName("Task")
        self.editor.setPlaceholderText("Ask Freefall to do something")
        self.editor.setToolTip("Press Enter to run")
        self.keycap = button("⌃Space", "keycap", 285, 56, 53, 20)
        self.keycap.setFont(font(11, mono=True))
        self.keycap.setShortcut("Ctrl+Space")
        self.keycap.setToolTip(self.talk.toolTip())
        self.group = QButtonGroup(self)
        self.modes = {}
        for i, key in enumerate(("dry-run", "background", "drive")):
            item = button(MODES[key][0], "mode", 16 + 110 * i, 100, 108, 24)
            item.setCheckable(True)
            self.group.addButton(item)
            self.modes[key] = item
        self.hint = label("", 14, 130, 332, 20, 12, False)
        self.section = label("Now", 14, 172, 325, 20, 11)
        self.timeline = Timeline(self)
        self.run_button = button("Run demo", "run", 262, 207, 74, 22)
        self.run_button.setShortcut("Ctrl+Return")
        self.editor.setFocus()

    def set_theme(self, dark: bool) -> None:
        self.dark = dark
        t = self.theme = self.timeline.theme = Theme(dark)
        self.options.setIcon(icon("gear", t.secondary))
        self.section.setStyleSheet(f"color:{t.muted}")
        self.brand.setStyleSheet(f"color:{t.ink}")
        self.hint.setStyleSheet(f"color:{t.secondary}")
        self.status.setStyleSheet(f"color:{t.secondary}")
        self.editor.setStyleSheet(
            f"QLineEdit {{ color:{t.ink}; background:transparent; border:none; placeholder-text-color:{'#999a9d' if dark else '#7b7b7c'} }}"
        )
        self.setStyleSheet(f"""
            QPushButton#mode, QPushButton#options, QPushButton#mic {{
                border:none; color:{t.ink}; border-radius:7px; background:transparent
            }}
            QPushButton#mode:hover, QPushButton#options:hover {{background:{t.edge}}}
            QPushButton#mode:checked {{background:{t.surface}}}
            QPushButton#mode[muted=true]:!checked {{color:{t.muted}}}
            QPushButton#mic:hover {{background:{t.tint};border-radius:15px}}
            QPushButton#keycap, QPushButton#run {{
                background:{t.surface}; border:1px solid {t.edge}; color:{t.secondary}; border-radius:5px
            }}
            QPushButton#run {{border-radius:11px; color:{t.ink}}}
            QPushButton#keycap:hover, QPushButton#run:hover {{border-color:{t.orange}}}
            QPushButton:focus {{border:1px solid {t.orange}}}
            QMenu {{background:{t.surface}; color:{t.ink}; padding:5px; border:1px solid {t.edge}}}
            QMenu::item {{padding:5px 25px;border-radius:4px}}
            QMenu::item:selected {{background:{t.tint}}}
            QMenu::item:disabled {{color:{t.muted}}}
            QMenu::separator {{height:1px;background:{t.edge};margin:4px}}
        """)
        self.update_modes()
        self.update()

    def update_modes(self) -> None:
        self.modes["dry-run" if self.mode == "guide" else self.mode].setChecked(True)
        for key, item in self.modes.items():
            mode = "guide" if key == "dry-run" and self.mode == "guide" else key
            item.setText(MODES[mode][0])
            item.setToolTip(MODES[mode][1])
            item.setProperty("muted", mode == "drive")
            item.setFont(font(12, item.isChecked()))
            item.style().polish(item)
            if item.isChecked() and not self.dark:
                shadow = QGraphicsDropShadowEffect(item)
                shadow.setBlurRadius(5 * self.devicePixelRatioF())
                shadow.setOffset(0, self.devicePixelRatioF())
                shadow.setColor(QColor(0, 0, 0, 23))
                item.setGraphicsEffect(shadow)
            else:
                item.setGraphicsEffect(None)
        self.hint.setText(MODES[self.mode][1])

    def update_actions(self, active: bool, recording: bool, demo: bool) -> None:
        self.active = active
        self.editor.setEnabled(not active)
        for item in self.modes.values():
            item.setEnabled(not active)
        self.talk.setEnabled(not active or recording)
        self.keycap.setEnabled(self.talk.isEnabled())
        self.talk.setIcon(icon("stop" if recording else "mic", self.theme.orange))
        self.talk.setAccessibleName("Transcribe" if recording else "Dictate")
        self.run_button.setGeometry(283 if active else 262, 207, 53 if active else 74, 22)
        self.run_button.setText("Stop" if active else "Run demo" if demo else "Run task")
        self.run_button.setIcon(icon("stop", self.theme.error) if active else QIcon())
        self.run_button.setIconSize(QSize(9, 9))

    def paintEvent(self, event):
        t = self.theme
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(t.edge), 0.5))
        p.setBrush(QColor(t.surface))
        p.drawRoundedRect(QRectF(0, 0, 360, 381), 14, 14)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(15, 17, 14, 14, self.windowIcon().pixmap(64, 64))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(t.status(self.status.text())))
        p.drawEllipse(QPointF(306 - self.status.fontMetrics().horizontalAdvance(self.status.text()), 24), 3, 3)
        p.setBrush(QColor(t.card))
        p.setPen(QPen(QColor("#292b31" if self.dark else "#e5e6e8"), 0.65))
        p.drawRoundedRect(QRectF(14, 46, 332, 40), 8, 8)
        p.setPen(QPen(QColor(t.orange), 1.2))
        p.drawEllipse(QPointF(34, 66), 14, 14)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(14, 98, 332, 28), 9, 9)
        p.fillRect(0, 160, 360, 1, QColor("#44464c" if self.dark else "#d1d1d1"))
        p.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() < 46:
            self.windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)
