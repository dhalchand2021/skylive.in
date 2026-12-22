"""Menu-bar / tray popover: exact port of PopoverView.swift (width 400)."""

from __future__ import annotations

import math
import shutil
import subprocess
import time
from PyQt6.QtCore import QSize, QPoint, QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QRegion,
    QIcon,
    QPalette,
    QMouseEvent,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QListView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .components import (
    CanopySwitch,
    DropMark,
    Keycap,
    ModeSegments,
    StepGlyph,
    format_duration,
    link_button,
    primary_button,
    secondary_button,
)
from .state import AppState, provider_named
from .theme import BuddyState, Palette, Radius, Typography


def _enable_x11_blur(widget: QWidget) -> None:
    """Request compositor blur-behind on X11 (KWin / Picom) if available."""
    if not shutil.which("xprop"):
        return
    try:
        wid = int(widget.winId())
        subprocess.Popen(
            [
                "xprop",
                "-id",
                str(wid),
                "-f",
                "_KDE_NET_WM_BLUR_BEHIND_REGION",
                "32c",
                "-set",
                "_KDE_NET_WM_BLUR_BEHIND_REGION",
                "0",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


class _GlassCard(QFrame):
    """Real Gaussian-blurred backdrop glass container with subtle neutral rim animation."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.phase: float = 0.0
        self.active_glow: bool = False
        self.backdrop: QPixmap | None = None
        self.backdrop_origin = QPoint()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def paintEvent(self, event: object) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        rad = 20.0

        clip = QPainterPath()
        clip.addRoundedRect(r, rad, rad)
        p.setClipPath(clip)

        # Cover the raw desktop even if the compositor cannot blur windows.
        p.fillRect(r, QColor(32, 32, 34))
        if self.backdrop is not None and not self.backdrop.isNull():
            p.drawPixmap(self.backdrop_origin - self.mapToGlobal(QPoint()), self.backdrop)

        frost = QLinearGradient(0.0, 0.0, 0.0, r.height())
        frost.setColorAt(0.0, QColor(34, 34, 36, 159))
        frost.setColorAt(0.55, QColor(26, 26, 29, 149))
        frost.setColorAt(1.0, QColor(27, 27, 29, 164))
        p.fillRect(r, frost)

        # Subtle animated specular glass sheen
        cx = r.width() * (0.5 + 0.32 * math.cos(self.phase * 0.7))
        cy = r.height() * (0.35 + 0.22 * math.sin(self.phase * 0.5))
        sheen = QRadialGradient(cx, cy, max(r.width(), r.height()) * 0.68)
        sheen.setColorAt(0.0, QColor(255, 255, 255, 7 if not self.active_glow else 15))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(r, sheen)

        p.setClipping(False)

        # Crisp translucent glass border (brighter bottom/edges like Frosted Glass Effect)
        rim = QLinearGradient(0.0, 0.0, 0.0, r.height())
        rim.setColorAt(0.0, QColor(255, 255, 255, 61))
        rim.setColorAt(0.5, QColor(255, 255, 255, 33))
        rim.setColorAt(1.0, QColor(255, 255, 255, 42 if not self.active_glow else 80))
        p.setPen(QPen(rim, 1.4))
        p.drawRoundedRect(r, rad, rad)


def _divider(dark: bool) -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setFixedHeight(1)
    line.setStyleSheet(f"background: {Palette.hairline.css(dark)}; border: none;")
    return line


def _ago(started: float) -> str:
    s = max(0.0, time.time() - started)
    if s < 3600:
        return f"{max(1, int(s / 60))} m"
    if s < 86400:
        return f"{int(s / 3600)} h"
    return time.strftime("%a", time.localtime(started))


def _mic_icon(muted: bool) -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("#fcfcfc"), 4.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawRoundedRect(QRectF(23, 7, 18, 32), 9, 9)
    painter.drawArc(QRectF(14, 12, 36, 36), 180 * 16, 180 * 16)
    painter.drawLine(32, 48, 32, 56)
    painter.drawLine(24, 56, 40, 56)
    if muted:
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.setPen(QPen(Qt.GlobalColor.transparent, 13))
        painter.drawLine(10, 9, 55, 54)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setPen(pen)
        painter.drawLine(10, 9, 55, 54)
    painter.end()
    return QIcon(pix)


class _DragHeader(QWidget):
    """Move the frameless dashboard without intercepting the settings button."""

    def __init__(self) -> None:
        super().__init__()
        self._offset: QPoint | None = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip("Drag to move Freefall")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        window = self.window()
        handle = window.windowHandle()
        if handle and handle.startSystemMove():
            event.accept()
            return
        self._offset = event.globalPosition().toPoint() - window.frameGeometry().topLeft()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._offset = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)


class WindowPicker(QComboBox):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.setFixedHeight(44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("Background window")
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMaxVisibleItems(6)
        self.setView(QListView())
        self.view().setMouseTracking(True)
        self.view().setSpacing(2)
        self.view().setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view().setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setStyleSheet("""
            QComboBox {font-size: 13px; padding: 0 12px;}
            QComboBox QAbstractItemView {
                background: #212125; color: #eeeeef; outline: none; padding: 5px;
                border: 1px solid #515155; border-radius: 15px; font-size: 13px;
            }
            QListView::item {height: 32px; padding: 0 10px; border-radius: 10px;}
            QListView::item:selected {background: #304365; color: #f8fbff;}
            QListView::item:hover {background: #39393e;}
            QScrollBar:vertical {background:transparent; width:6px; margin:8px 0;}
            QScrollBar::handle:vertical {background:#64646b; border-radius:3px; min-height:22px;}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {height:0;}
        """)
        self.activated.connect(lambda i: state.choose_window(self.itemData(i) or ""))
        self.currentTextChanged.connect(self.setToolTip)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        opened = self.view().isVisible()
        selected = bool(self.currentData())
        edge = "#78aaff" if opened or self.hasFocus() else ("#818185" if self.underMouse() else "#55555b")
        p.setPen(QPen(QColor(edge), 1))
        p.setBrush(QColor(32, 32, 36, 210) if self.underMouse() else QColor(23, 23, 26, 175))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6), 21, 21)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#92bcff" if selected else "#c9cbd2"), 1.45))
        p.drawRoundedRect(QRectF(15, 15, 17, 14), 3, 3)
        p.drawLine(16, 20, 31, 20)
        p.setFont(self.font())
        p.setPen(QColor("#fafaff" if selected else "#c5c6cd"))
        label = p.fontMetrics().elidedText(self.currentText(), Qt.TextElideMode.ElideMiddle, self.width() - 82)
        p.drawText(self.rect().adjusted(43, 0, -36, 0), Qt.AlignmentFlag.AlignVCenter, label)
        p.setPen(QPen(QColor("#c9cbd2"), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        x = self.width() - 23
        d = -2 if opened else 2
        p.drawLine(x - 4, 22 - d, x, 22 + d)
        p.drawLine(x, 22 + d, x + 4, 22 - d)
        p.end()

    def wheelEvent(self, event):
        # Scrolling the panel must never select a different capture target.
        event.ignore()

    def showPopup(self):
        from .background import choices

        self.clear()
        self.addItem("Select a window…", "")
        try:
            for label in choices():
                self.addItem(label, label)
        except Exception:
            self.addItem("X11 window list unavailable", "")
        self.setCurrentIndex(max(0, self.findData(self.state.private_app)))
        super().showPopup()
        popup = self.view().window()
        if popup is not self.window():
            popup.setStyleSheet("QFrame {background:#212125; border:none;}")
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(popup.rect()), 15, 15)
            popup.setMask(QRegion(shape.toFillPolygon().toPolygon()))
        self.update()


class PopoverWindow(QWidget):
    """Draggable Freefall command popover."""

    def __init__(self, state: AppState) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.state = state
        self.setFixedWidth(400)

        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)

        self._card = _GlassCard(self)
        self._card_lay = QVBoxLayout(self._card)
        self._card_lay.setContentsMargins(0, 0, 0, 0)
        self._card_lay.setSpacing(0)
        self._root.addWidget(self._card)

        self._fade_anim: QPropertyAnimation | None = None

        self._build_ui()
        self.state.changed.connect(self.refresh)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(50)
        self._tick_timer.timeout.connect(self._tick_now)
        self._tick_timer.start()

        self.refresh()

    def _build_ui(self) -> None:
        dark = True
        self._card.setStyleSheet("QFrame#PopoverCard { background: transparent; border: none; }")
        self._card.setObjectName("PopoverCard")

        # Header
        hdr = _DragHeader()
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(18, 15, 18, 13)
        hl.setSpacing(8)
        hl.addWidget(DropMark(16))
        title = QLabel("Freefall")
        title.setFont(Typography.headline())
        title.setStyleSheet("color: #f8faff; font-size: 17px; font-weight: 700;")
        hl.addWidget(title)
        hl.addStretch(1)

        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet("color: #c8c8cf; font-size: 9px;")
        self._status_lbl = QLabel("Not connected")
        self._status_lbl.setFont(Typography.caption())
        self._status_lbl.setStyleSheet("color: #e1e1e4;")
        hl.addWidget(self._status_dot)
        hl.addWidget(self._status_lbl)

        for child in hdr.findChildren(QWidget):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

        gear = QPushButton("⚙")
        gear.setFixedSize(24, 24)
        gear.setCursor(Qt.CursorShape.PointingHandCursor)
        gear.setToolTip("Settings")
        gear.setStyleSheet(
            f"QPushButton {{ color: #e1e1e4; background: transparent; border: none; font-size: 14px; }}"
            f"QPushButton:hover {{ color: {Palette.ink.css(dark)}; }}"
        )
        gear.clicked.connect(lambda: (self.hide(), self.state.openSettingsRequested.emit()))
        hl.addWidget(gear)
        self._card_lay.addWidget(hdr)

        # Sending banner
        self._sending_lbl = QLabel()
        self._sending_lbl.setFont(Typography.callout())
        self._sending_lbl.setWordWrap(True)
        self._sending_lbl.setContentsMargins(14, 0, 14, 10)
        self._sending_lbl.setStyleSheet("color: #e1e1e4;")
        self._card_lay.addWidget(self._sending_lbl)

        # Model offer card
        self._offer_box = QFrame()
        self._offer_box.setStyleSheet(
            f"QFrame {{ background: {Palette.surfaceSunken.css(dark)}; "
            f"border: 1px solid {Palette.hold.css(dark)}; border-radius: {Radius.card}px; }}"
        )
        ol = QVBoxLayout(self._offer_box)
        ol.setContentsMargins(10, 10, 10, 10)
        ol.setSpacing(8)
        self._offer_note = QLabel()
        self._offer_note.setFont(Typography.callout())
        self._offer_note.setWordWrap(True)
        self._offer_note.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        ol.addWidget(self._offer_note)
        orow = QHBoxLayout()
        orow.setSpacing(10)
        self._offer_btn = primary_button("Use a real model")
        self._offer_btn.clicked.connect(lambda: (self.hide(), self.state.openSettingsRequested.emit()))
        orow.addWidget(self._offer_btn)
        orow.addStretch(1)
        ol.addLayout(orow)

        offer_wrap = QWidget()
        owl = QVBoxLayout(offer_wrap)
        owl.setContentsMargins(14, 0, 14, 10)
        owl.addWidget(self._offer_box)
        self._offer_wrap = offer_wrap
        self._card_lay.addWidget(self._offer_wrap)

        # Ask field
        ask_wrap = QWidget()
        awl = QHBoxLayout(ask_wrap)
        awl.setContentsMargins(18, 0, 18, 0)
        ask_box = QFrame()
        ask_box.setFixedHeight(46)
        ask_box.setObjectName("Composer")
        ask_box.setStyleSheet(
            "QFrame#Composer {background: rgba(30,30,33,185); border: 1px solid rgba(255,255,255,60); border-radius: 22px;}"
        )
        abl = QHBoxLayout(ask_box)
        abl.setContentsMargins(6, 6, 6, 6)
        abl.setSpacing(8)

        self._mic_btn = QPushButton()
        self._mic_off, self._mic_on = _mic_icon(True), _mic_icon(False)
        self._mic_btn.setIconSize(QSize(16, 16))
        self._mic_btn.setFixedSize(32, 32)
        self._mic_btn.setStyleSheet("""
            QPushButton { background: transparent; border: none; border-radius: 16px; }
            QPushButton:hover { background: #2c2c2e; }
            QPushButton:pressed { background: #414144; }
            QPushButton:focus { border: 1px solid #868689; }
        """)
        self._mic_btn.setAccessibleName("Microphone")
        self._mic_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mic_btn.clicked.connect(self._toggle_mic)
        abl.addWidget(self._mic_btn)

        self._ask_edit = QLineEdit()
        self._ask_edit.setPlaceholderText("Ask Freefall…")
        self._ask_edit.setFont(Typography.body())
        self._ask_edit.setStyleSheet(
            f"QLineEdit {{ color: {Palette.ink.css(dark)}; background: transparent; border: none; }}"
        )
        colors = self._ask_edit.palette()
        colors.setColor(QPalette.ColorRole.PlaceholderText, QColor("#c3c3c9"))
        self._ask_edit.setPalette(colors)
        self._ask_edit.returnPressed.connect(self._on_submit)
        abl.addWidget(self._ask_edit, 1)

        self._send_btn = QPushButton("↑")
        self._send_btn.setFixedSize(self._mic_btn.size())
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setToolTip("Send")
        self._send_btn.setStyleSheet(
            "QPushButton {color: white; background: #2876ed; border: none; border-radius: 16px; font-size: 19px; font-weight: 700;} QPushButton:hover {background: #438afa;} QPushButton:pressed {background: #1956c5;}"
        )
        self._send_btn.clicked.connect(self._on_submit)
        abl.addWidget(self._send_btn)

        awl.addWidget(ask_box)
        self._card_lay.addWidget(ask_wrap)

        # Live mic level bar (visible while listening)
        self._mic_bar_wrap = QWidget()
        mbl = QHBoxLayout(self._mic_bar_wrap)
        mbl.setContentsMargins(18, 9, 18, 0)
        mbl.setSpacing(8)
        self._mic_lbl = QLabel("Listening…")
        self._mic_lbl.setFont(Typography.caption())
        self._mic_lbl.setStyleSheet(f"color: {Palette.canopy.css(dark)};")
        mbl.addWidget(self._mic_lbl)
        self._mic_meter = QProgressBar()
        self._mic_meter.setRange(0, 100)
        self._mic_meter.setValue(0)
        self._mic_meter.setTextVisible(False)
        self._mic_meter.setFixedHeight(8)
        mbl.addWidget(self._mic_meter, 1)
        self._mic_bar_wrap.setVisible(False)
        self._card_lay.addWidget(self._mic_bar_wrap)

        # Talk hint
        hint_w = QWidget()
        hwl = QHBoxLayout(hint_w)
        hwl.setContentsMargins(18, 9, 18, 0)
        hwl.setSpacing(5)
        l1 = QLabel("Hold")
        l1.setFont(Typography.caption())
        l1.setStyleSheet("color: #e1e1e4;")
        hwl.addWidget(l1)
        self._talk_keycap = Keycap(self.state.talk_shortcut)
        hwl.addWidget(self._talk_keycap)
        l2 = QLabel("to talk from any app")
        l2.setFont(Typography.caption())
        l2.setStyleSheet("color: #e1e1e4;")
        hwl.addWidget(l2)
        hwl.addStretch(1)
        self._card_lay.addWidget(hint_w)

        self._heard_lbl = QLabel()
        self._heard_lbl.setFont(Typography.caption())
        self._heard_lbl.setWordWrap(True)
        self._heard_lbl.setContentsMargins(14, 4, 14, 0)
        self._heard_lbl.setStyleSheet(f"color: {Palette.canopy.css(dark)};")
        self._heard_lbl.setVisible(False)
        self._card_lay.addWidget(self._heard_lbl)

        # Live AI status banner (Thinking / Working / Waiting + Stop)
        self._state_banner = QFrame()
        self._state_banner.setVisible(False)
        sbl = QHBoxLayout(self._state_banner)
        sbl.setContentsMargins(14, 6, 14, 2)
        sbl.setSpacing(8)
        self._state_banner_dot = QLabel("●")
        self._state_banner_dot.setStyleSheet(f"color: {Palette.canopy.css(dark)}; font-size: 10px;")
        sbl.addWidget(self._state_banner_dot)
        self._state_banner_lbl = QLabel("Thinking…")
        self._state_banner_lbl.setFont(Typography.label())
        self._state_banner_lbl.setStyleSheet(f"color: {Palette.ink.css(dark)};")
        sbl.addWidget(self._state_banner_lbl, 1)
        sb_stop = QPushButton("■ Stop")
        sb_stop.setFixedHeight(22)
        sb_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        sb_stop.setStyleSheet(
            f"QPushButton {{ color: {Palette.ink.css(dark)}; background: {Palette.surfaceSunken.css(dark)}; "
            f"border: 1px solid {Palette.hairlineStrong.css(dark)}; border-radius: 11px; padding: 0 8px; font-size: 11px; font-weight: 600; }}"
        )
        sb_stop.clicked.connect(self.state.stop)
        sbl.addWidget(sb_stop)
        self._card_lay.addWidget(self._state_banner)

        # Mode section (Live + ModeSegments + Note)
        mode_w = QWidget()
        mwl = QVBoxLayout(mode_w)
        mwl.setContentsMargins(18, 17, 18, 15)
        mwl.setSpacing(10)

        live_row = QHBoxLayout()
        live_row.setSpacing(8)
        self._live_dot = QLabel("●")
        self._live_dot.setStyleSheet("color: #c8c8cf; font-size: 9px;")
        live_row.addWidget(self._live_dot)
        lv_col = QVBoxLayout()
        lv_col.setSpacing(1)
        lv_title = QLabel("Live")
        lv_title.setFont(Typography.label())
        lv_title.setStyleSheet(f"color: {Palette.ink.css(dark)};")
        self._live_sub = QLabel("Talk while it watches and acts")
        self._live_sub.setFont(Typography.caption())
        self._live_sub.setStyleSheet("color: #e1e1e4;")
        lv_col.addWidget(lv_title)
        lv_col.addWidget(self._live_sub)
        live_row.addLayout(lv_col, 1)
        self._live_sw = CanopySwitch(self.state.live)
        self._live_sw.toggledValue.connect(self._on_live_toggle)
        live_row.addWidget(self._live_sw)
        mwl.addLayout(live_row)

        self._mode_seg = ModeSegments(self.state.mode, self.state.drive_consent)
        self._mode_seg.modeChanged.connect(self.state.set_mode)
        mwl.addWidget(self._mode_seg)

        self._picker = WindowPicker(self.state)
        mwl.addWidget(self._picker)
        self._mode_note = QLabel()
        self._mode_note.setFont(Typography.callout())
        self._mode_note.setWordWrap(True)
        self._mode_note.setStyleSheet("color: #e1e1e4;")
        mwl.addWidget(self._mode_note)
        self._card_lay.addWidget(mode_w)

        # Activity container (Answer + Now + Recent)
        self._activity = QWidget()
        self._act_lay = QVBoxLayout(self._activity)
        self._act_lay.setContentsMargins(0, 0, 0, 0)
        self._act_lay.setSpacing(0)

        # Answer card
        self._answer_wrap = QWidget()
        awl2 = QVBoxLayout(self._answer_wrap)
        awl2.setContentsMargins(0, 0, 0, 0)
        awl2.setSpacing(0)
        awl2.addWidget(_divider(dark))
        ans_inner = QWidget()
        ail = QVBoxLayout(ans_inner)
        ail.setContentsMargins(18, 14, 18, 14)
        ans_card = QFrame()
        ans_card.setStyleSheet(
            f"QFrame {{ background: {Palette.surfaceSunken.css(dark)}; border-radius: {Radius.card}px; }}"
        )
        acl = QVBoxLayout(ans_card)
        acl.setContentsMargins(10, 10, 10, 10)
        acl.setSpacing(8)
        ahdr = QHBoxLayout()
        self._ans_hdr = QLabel("Answer")
        self._ans_hdr.setFont(Typography.caption())
        self._ans_hdr.setStyleSheet("color: #c8c8cf;")
        ahdr.addWidget(self._ans_hdr)
        ahdr.addStretch(1)
        dis_btn = link_button("Dismiss")
        dis_btn.clicked.connect(self._dismiss_answer)
        ahdr.addWidget(dis_btn)
        acl.addLayout(ahdr)

        self._ans_text = QLabel()
        self._ans_text.setFont(Typography.body())
        self._ans_text.setWordWrap(True)
        self._ans_text.setStyleSheet(f"color: {Palette.ink.css(dark)};")
        acl.addWidget(self._ans_text)

        abtns = QHBoxLayout()
        abtns.setSpacing(8)
        cp_btn = secondary_button("Copy")
        cp_btn.clicked.connect(self.state.copy_answer)
        abtns.addWidget(cp_btn)
        self._ins_btn = secondary_button("Insert")
        self._ins_btn.clicked.connect(self.state.insert_answer)
        abtns.addWidget(self._ins_btn)
        abtns.addStretch(1)
        self._ans_note = QLabel()
        self._ans_note.setFont(Typography.caption())
        self._ans_note.setStyleSheet("color: #e1e1e4;")
        abtns.addWidget(self._ans_note)
        acl.addLayout(abtns)
        ail.addWidget(ans_card)
        awl2.addWidget(ans_inner)
        self._act_lay.addWidget(self._answer_wrap)

        # Now card
        self._now_wrap = QWidget()
        nwl = QVBoxLayout(self._now_wrap)
        nwl.setContentsMargins(0, 0, 0, 0)
        nwl.setSpacing(0)
        nwl.addWidget(_divider(dark))
        now_in = QWidget()
        nil = QVBoxLayout(now_in)
        nil.setContentsMargins(18, 14, 18, 14)
        nil.setSpacing(8)
        nlbl = QLabel("Now")
        nlbl.setFont(Typography.caption())
        nlbl.setStyleSheet("color: #c8c8cf;")
        nil.addWidget(nlbl)

        now_card = QFrame()
        now_card.setStyleSheet(
            f"QFrame {{ background: {Palette.surfaceSunken.css(dark)}; border-radius: {Radius.card}px; }}"
        )
        ncl = QVBoxLayout(now_card)
        ncl.setContentsMargins(10, 10, 10, 10)
        ncl.setSpacing(6)
        nhdr = QHBoxLayout()
        self._now_title = QLabel()
        self._now_title.setFont(Typography.headline())
        self._now_title.setStyleSheet(f"color: {Palette.ink.css(dark)};")
        nhdr.addWidget(self._now_title, 1)
        self._now_elapsed = QLabel("0:00")
        self._now_elapsed.setFont(Typography.mono())
        self._now_elapsed.setStyleSheet("color: #e1e1e4;")
        nhdr.addWidget(self._now_elapsed)
        stop_btn = QPushButton("■ Stop")
        stop_btn.setFixedHeight(22)
        stop_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        stop_btn.setStyleSheet(
            f"QPushButton {{ color: {Palette.ink.css(dark)}; background: {Palette.surface.css(dark)}; "
            f"border: 1px solid {Palette.hairlineStrong.css(dark)}; border-radius: 11px; padding: 0 8px; font-size: 11px; font-weight: 600; }}"
        )
        stop_btn.clicked.connect(self.state.stop)
        nhdr.addWidget(stop_btn)
        ncl.addLayout(nhdr)

        self._steps_lay = QVBoxLayout()
        self._steps_lay.setSpacing(2)
        ncl.addLayout(self._steps_lay)
        nil.addWidget(now_card)
        nwl.addWidget(now_in)
        self._act_lay.addWidget(self._now_wrap)

        # Recent section
        self._act_lay.addWidget(_divider(dark))
        rec_in = QWidget()
        ril = QVBoxLayout(rec_in)
        ril.setContentsMargins(18, 14, 18, 14)
        ril.setSpacing(6)
        rhdr = QHBoxLayout()
        rlbl = QLabel("Recent activity")
        rlbl.setFont(Typography.caption())
        rlbl.setStyleSheet("color: #eef4ff; font-size: 13px; font-weight: 600;")
        rhdr.addWidget(rlbl)
        rhdr.addStretch(1)
        see_all = link_button("See all")
        see_all.clicked.connect(lambda: (self.hide(), self.state.openHistoryRequested.emit()))
        rhdr.addWidget(see_all)
        ril.addLayout(rhdr)

        self._recent_lay = QVBoxLayout()
        self._recent_lay.setSpacing(6)
        ril.addLayout(self._recent_lay)
        self._act_lay.addWidget(rec_in)

        self._card_lay.addWidget(self._activity)
        self._card_lay.addWidget(_divider(dark))

        # Footer
        ftr = QWidget()
        fl = QHBoxLayout(ftr)
        fl.setContentsMargins(18, 12, 18, 12)
        fl.setSpacing(14)
        hist_btn = link_button("History")
        hist_btn.clicked.connect(lambda: (self.hide(), self.state.openHistoryRequested.emit()))
        fl.addWidget(hist_btn)
        set_btn = link_button("Settings")
        set_btn.clicked.connect(lambda: (self.hide(), self.state.openSettingsRequested.emit()))
        fl.addWidget(set_btn)
        fl.addStretch(1)
        quit_btn = link_button("Quit")
        quit_btn.clicked.connect(lambda: QApplication.quit())
        fl.addWidget(quit_btn)
        self._card_lay.addWidget(ftr)

    def _on_submit(self) -> None:
        txt = self._ask_edit.text().strip()
        if txt:
            self._ask_edit.clear()
            self.state.ask(txt)

    def _on_live_toggle(self, on: bool) -> None:
        self.state.live = on
        self.state.changed.emit()

    def _dismiss_answer(self) -> None:
        self.state.answer = None
        self.state.answer_note = None
        self.state.changed.emit()

    def _toggle_mic(self) -> None:
        if self.state.listening:
            self.state.stop_listening()
        else:
            self.state.start_listening()

    def focus_input(self) -> None:
        self._ask_edit.setFocus()

    def _capture_blurred_backdrop(self) -> None:
        # Only keep blurred pixels in memory. Sample them as the panel moves.
        from PIL import Image, ImageFilter

        self._card.backdrop = None
        screen = QApplication.screenAt(self.frameGeometry().center()) or self.screen()
        if screen is None:
            return
        shot = screen.grabWindow(0)
        if shot.isNull():
            return
        size = screen.geometry().size()
        small = shot.scaled(
            max(1, size.width() // 4),
            max(1, size.height() // 4),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        image = small.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        raw = image.constBits().asstring(image.sizeInBytes())
        pixels = Image.frombytes("RGBA", (image.width(), image.height()), raw)
        blurred = pixels.filter(ImageFilter.GaussianBlur(3.5)).convert("RGB")
        blurred = blurred.point([round(v * (1 - 0.27 * (v / 255) ** 2)) for v in range(256)] * 3)
        data = blurred.tobytes()
        result = QImage(data, blurred.width, blurred.height, blurred.width * 3, QImage.Format.Format_RGB888)
        # Keep dark surfaces translucent while limiting glare over white pages.
        self._card.backdrop_origin = screen.geometry().topLeft()
        self._card.backdrop = QPixmap.fromImage(result.copy()).scaled(
            size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        )

    def moveEvent(self, event):
        super().moveEvent(event)
        if hasattr(self, "_card"):
            self._card.update()

    def hideEvent(self, event):
        self._card.backdrop = None
        super().hideEvent(event)

    def showEvent(self, event: object) -> None:  # noqa: N802
        self.setWindowOpacity(0.0)
        self._capture_blurred_backdrop()
        super().showEvent(event)  # type: ignore[arg-type]
        _enable_x11_blur(self)
        anim = QPropertyAnimation(self, b"windowOpacity", self)
        anim.setDuration(180)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade_anim = anim
        anim.start()

    def _tick_now(self) -> None:
        if self.isVisible():
            bs = self.state.buddy.state
            self._card.active_glow = self.state.listening or bs in (
                BuddyState.THINKING,
                BuddyState.WORKING,
                BuddyState.WAITING,
            )
            self._card.phase = (self._card.phase + (0.09 if self._card.active_glow else 0.04)) % (2.0 * math.pi)
            self._card.update()
        if self.state.listening:
            self._mic_meter.setValue(int(min(1.0, max(0.0, self.state.buddy.mic_level)) * 100))
        cur = self.state.current
        if cur is not None:
            s = int(cur.duration)
            self._now_elapsed.setText(f"{s // 60}:{s % 60:02d}")

    def refresh(self) -> None:
        dark = True
        self._mic_bar_wrap.setVisible(self.state.listening)
        if self.state.listening:
            src = self.state.detect_clean_mic_source() or "Mic"
            self._mic_lbl.setText(f"Listening ({src})…")
            self._mic_btn.setIcon(self._mic_on)
            self._mic_btn.setToolTip("Stop listening")
        else:
            self._mic_meter.setValue(0)
            self._mic_btn.setIcon(self._mic_off)
            self._mic_btn.setToolTip("Start listening")
        # Status
        if self.state.status == "off":
            st_txt, st_col = "Not connected", Palette.ink3.css(dark)
        elif self.state.status == "connecting":
            st_txt, st_col = "Connecting", Palette.hold.css(dark)
        elif self.state.status == "unreachable":
            st_txt, st_col = "Not reachable", Palette.cutaway.css(dark)
        else:
            bs = self.state.buddy.state
            if bs == BuddyState.IDLE:
                st_txt, st_col = "Ready", Palette.landed.css(dark)
            else:
                st_txt, st_col = bs.word, bs.dot_color(dark).name()
        self._status_lbl.setText(st_txt)
        self._status_dot.setStyleSheet(f"color: {st_col}; font-size: 9px;")

        bs = self.state.buddy.state
        show_banner = self.state.status == "connected" and bs in (
            BuddyState.THINKING,
            BuddyState.WORKING,
            BuddyState.WAITING,
        )
        self._state_banner.setVisible(show_banner)
        if show_banner:
            self._state_banner_dot.setStyleSheet(f"color: {bs.dot_color(dark).name()}; font-size: 10px;")
            self._state_banner_lbl.setText(f"{self.state.buddy.label_text or bs.word}…")

        self._sending_lbl.setVisible(self.state.status == "connected")
        self._sending_lbl.setText(f"●  {self.state.sending_text}")

        offer = self.state.model_offer
        self._offer_wrap.setVisible(offer is not None)
        if offer:
            self._offer_note.setText(offer["note"])
            self._offer_btn.setText(offer["title"])

        self._talk_keycap.setText(self.state.talk_shortcut)
        self._heard_lbl.setVisible(bool(self.state.last_transcript))
        if self.state.last_transcript:
            self._heard_lbl.setText(f'Heard: "{self.state.last_transcript}"')
        self._mode_seg.set_mode(self.state.mode, self.state.drive_consent)

        self._picker.setVisible(self.state.single_window)
        if not self._picker.view().isVisible() and self._picker.currentData() != self.state.private_app:
            self._picker.clear()
            self._picker.addItem(self.state.private_app or "Select a window…", self.state.private_app)
        if self.state.single_window and not self.state.private_app:
            self._mode_note.setText("Select a window above. Capture is paused.")
        elif self.state.single_window and self.state.brain_note:
            self._mode_note.setTextFormat(Qt.TextFormat.PlainText)
            self._mode_note.setText(str(self.state.brain_note)[:120])
        elif self.state.mode == "drive" and self.state.single_window:
            self._mode_note.setText("Drive requires Whole screen in Privacy. Use Background for one window.")
        elif provider_named(self.state.provider).scripted and self.state.mode != "guide":
            self._mode_note.setText("The Demo model always runs as a dry run (or Guide): it plans and clicks nothing.")
        else:
            from .components import INPUT_MODES

            note = next((n for k, _, n in INPUT_MODES if k == self.state.mode), "")
            self._mode_note.setText(note)

        # Answer
        self._answer_wrap.setVisible(self.state.answer is not None)
        if self.state.answer is not None:
            self._ans_hdr.setText("What happened" if self.state.answer_is_problem else "Answer")
            self._ans_text.setText(self.state.answer)
            self._ins_btn.setVisible(not self.state.answer_is_problem)
            self._ans_note.setText(self.state.answer_note or "")

        # Now
        cur = self.state.current
        self._now_wrap.setVisible(cur is not None)
        if cur is not None:
            self._now_title.setText(cur.title)
            self._tick_now()
            while self._steps_lay.count():
                it = self._steps_lay.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            for st in cur.steps[-6:]:
                row = QWidget()
                rl = QHBoxLayout(row)
                rl.setContentsMargins(0, 2, 0, 2)
                rl.setSpacing(8)
                rl.addWidget(StepGlyph(st.status))
                lbl = QLabel(st.text)
                lbl.setFont(Typography.body())
                lbl.setStyleSheet(f"color: {Palette.ink.css(dark)};")
                rl.addWidget(lbl, 1)
                if st.total_ms > 0:
                    ms_lbl = QLabel(f"{st.total_ms / 1000:.1f} s")
                    ms_lbl.setFont(Typography.mono())
                    ms_lbl.setStyleSheet("color: #c8c8cf;")
                    rl.addWidget(ms_lbl)
                self._steps_lay.addWidget(row)

        # Recent
        while self._recent_lay.count():
            it = self._recent_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        recs = self.state.recent
        if not recs:
            empty = QLabel("Nothing yet. Ask for something above.")
            empty.setFont(Typography.callout())
            empty.setStyleSheet("color: #e1e1e4;")
            self._recent_lay.addWidget(empty)
        else:
            for t in recs:
                row = QWidget()
                rl = QHBoxLayout(row)
                rl.setContentsMargins(0, 2, 0, 2)
                rl.setSpacing(8)
                rl.addWidget(StepGlyph("todo" if t.mode == "dry-run" else "done" if t.landed else "failed"))
                tl = QLabel(t.title)
                tl.setFont(Typography.body())
                tl.setStyleSheet(f"color: {Palette.ink.css(dark)};")
                tl.setToolTip(t.title)
                tl.setTextFormat(Qt.TextFormat.PlainText)
                tl.setText(tl.fontMetrics().elidedText(t.title, Qt.TextElideMode.ElideRight, 235))
                rl.addWidget(tl, 1)
                dl = QLabel(format_duration(t.duration))
                dl.setFont(Typography.mono())
                dl.setStyleSheet("color: #c8c8cf;")
                rl.addWidget(dl)
                al = QLabel(_ago(t.started))
                al.setFont(Typography.caption())
                al.setStyleSheet("color: #c8c8cf;")
                rl.addWidget(al)
                self._recent_lay.addWidget(row)

        self.adjustSize()
