"""Onboarding wizard: exact port of OnboardingView.swift, OnboardingArt.swift,
OnboardingAgentStep.swift, and OnboardingVoiceStep.swift (720 x 700).
"""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .components import CanopySwitch, DropMark, Keycap, secondary_button
from .overlay_window import build_drop_path
from .state import LOCAL_SPEECH_MODELS, LOCAL_TTS_MODELS, AppState, provider_named
from .theme import OB, BuddyState, Gradient, Palette, Typography, hex_color, is_dark_mode
from .x11_native import list_open_apps


STEPS = ["agent", "share", "permissions", "voice", "practice"]
STEP_TITLES = {
    "agent": ("Pick an agent", "Choose which AI model plans and acts for you."),
    "share": ("What Freefall sends", "Nothing is captured or sent until you agree below."),
    "permissions": ("Permissions", "Freefall needs screen, input and microphone access on Linux."),
    "voice": ("Voice", "Talk from any app, or keep speech on this machine."),
    "practice": ("Practice run", "Watch the Drop try a safe dry-run before you start."),
}


class SkyBanner(QWidget):
    """Sky gradient banner with ShareArt, PermissionsArt, or animated PracticeStage."""

    def __init__(self, state: AppState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.state = state
        self.mode = "share"  # share | permissions | practice
        self.practice_phase = 0  # 0=idle, 1=asked, 2=clickField, 3=typing, 4=pressSearch, 5=done
        self._anim_t = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        h = {"share": 160, "permissions": 132, "practice": 168}.get(mode, 0)
        self.setFixedHeight(h)
        self.setVisible(h > 0)
        self.update()

    def run_practice(self) -> None:
        self.practice_phase = 1
        self._anim_t = 0.0
        self._timer.start()
        self.update()

    def _tick(self) -> None:
        self._anim_t += 0.033
        if self._anim_t < 0.9:
            self.practice_phase = 1
        elif self._anim_t < 1.8:
            self.practice_phase = 2
        elif self._anim_t < 2.7:
            self.practice_phase = 3
        elif self._anim_t < 3.5:
            self.practice_phase = 4
        else:
            self.practice_phase = 5
            self._timer.stop()
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = is_dark_mode()
        cols = OB.skyDark if dark else OB.skyLight
        grad = QLinearGradient(0, 0, 0, self.height())
        for i, h in enumerate(cols):
            grad.setColorAt(i / max(1, len(cols) - 1), hex_color(h))
        p.fillRect(self.rect(), QBrush(grad))

        if self.mode == "share":
            self._paint_share_art(p)
        elif self.mode == "permissions":
            self._paint_permissions_art(p)
        elif self.mode == "practice":
            self._paint_practice_stage(p)

    def _paint_share_art(self, p: QPainter) -> None:
        cx = self.width() / 2.0
        # Mini window
        win = QRectF(cx - 210, 22, 190, 112)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 35))
        p.drawRoundedRect(win.translated(0, 6), 10, 10)
        p.setBrush(QColor(255, 255, 255))
        p.drawRoundedRect(win, 10, 10)
        for i, c in enumerate((0xFF5F57, 0xFEBC2E, 0x28C840)):
            p.setBrush(hex_color(c))
            p.drawEllipse(QPointF(win.left() + 14 + i * 13, win.top() + 13), 4, 4)
        p.setBrush(QColor(0, 0, 0, 18))
        p.drawRoundedRect(QRectF(win.left() + 10, win.top() + 28, 56, 72), 5, 5)
        for i, w in enumerate((96, 80, 104, 60)):
            p.drawRoundedRect(QRectF(win.left() + 74, win.top() + 30 + i * 13, w, 5), 2.5, 2.5)

        # Dots + arrow
        for i in range(5):
            p.setBrush(QColor(255, 255, 255, 230))
            p.drawEllipse(QPointF(cx + i * 12 - 4, 78), 2.5, 2.5)

        # Recipient chip
        recs = self.state.recipients()
        chip_txt = recs[0] if recs else "This Linux machine"
        chip = QRectF(cx + 70, 62, 160, 32)
        p.setBrush(QColor(255, 255, 255, 240))
        p.drawRoundedRect(chip, 16, 16)
        p.setPen(hex_color(0x15171C))
        p.setFont(Typography.label())
        p.drawText(chip, Qt.AlignmentFlag.AlignCenter, chip_txt)

    def _paint_permissions_art(self, p: QPainter) -> None:
        tiles = [("Act", True), ("See", True), ("Hear", True)]
        total_w = 3 * 78 + 2 * 26
        x0 = (self.width() - total_w) / 2.0
        for i, (word, ok) in enumerate(tiles):
            x = x0 + i * (78 + 26)
            box = QRectF(x, 16, 78, 78)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 30))
            p.drawRoundedRect(box.translated(0, 4), 20, 20)
            p.setBrush(QColor(255, 255, 255))
            p.drawRoundedRect(box, 20, 20)
            p.setPen(hex_color(0x15171C))
            p.setFont(Typography.font(24, QFont.Weight.DemiBold))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, ["🖱", "🖥", "🎙"][i])
            if ok:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(hex_color(0x137A50))
                p.drawEllipse(QPointF(box.right() - 4, box.top() + 4), 10, 10)
                p.setPen(QColor(255, 255, 255))
                p.setFont(Typography.font(10, QFont.Weight.Bold))
                p.drawText(QRectF(box.right() - 14, box.top() - 6, 20, 20), Qt.AlignmentFlag.AlignCenter, "✓")
            lbl_box = QRectF(x + 14, 100, 50, 22)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 230))
            p.drawRoundedRect(lbl_box, 11, 11)
            p.setPen(hex_color(0x15171C))
            p.setFont(Typography.label())
            p.drawText(lbl_box, Qt.AlignmentFlag.AlignCenter, word)

    def _paint_practice_stage(self, p: QPainter) -> None:
        card = QRectF(150, 22, 380, 126)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 38))
        p.drawRoundedRect(card.translated(0, 8), 12, 12)
        p.setBrush(QColor(255, 255, 255))
        p.drawRoundedRect(card, 12, 12)

        for i, c in enumerate((0xFF5F57, 0xFEBC2E, 0x28C840)):
            p.setBrush(hex_color(c))
            p.drawEllipse(QPointF(card.left() + 20 + i * 14, card.top() + 18), 4.5, 4.5)
        p.setPen(hex_color(0x15171C))
        p.setFont(Typography.headline())
        p.drawText(
            QRectF(card.left() + 66, card.top() + 10, 200, 18), Qt.AlignmentFlag.AlignVCenter, "Practice: Directory"
        )

        # Search field
        fld = QRectF(card.left() + 16, card.top() + 41, 230, 28)
        fld_active = self.practice_phase in (2, 3)
        p.setPen(QPen(hex_color(0xC93C12 if fld_active else 0xD5D8DE), 2.0 if fld_active else 1.0))
        p.setBrush(QColor(255, 255, 255))
        p.drawRoundedRect(fld, 7, 7)
        q_txt = "Jev" if self.practice_phase >= 3 else "Search people"
        p.setPen(hex_color(0x15171C if self.practice_phase >= 3 else 0x50555F))
        p.setFont(Typography.body())
        p.drawText(fld.adjusted(10, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter, q_txt)

        # Search button
        btn = QRectF(fld.right() + 8, fld.top(), 76, 28)
        btn_active = self.practice_phase == 4
        p.setPen(QPen(hex_color(0xC93C12 if btn_active else 0xD5D8DE), 2.0 if btn_active else 1.0))
        p.setBrush(hex_color(0xEEF0F3))
        p.drawRoundedRect(btn, 7, 7)
        p.setPen(hex_color(0x15171C))
        p.setFont(Typography.label())
        p.drawText(btn, Qt.AlignmentFlag.AlignCenter, "Search")

        # Result line
        res_txt = "✓  Results for Jev: Jev Lindqvist" if self.practice_phase == 5 else "No search yet"
        p.setPen(hex_color(0x137A50 if self.practice_phase == 5 else 0x50555F))
        p.setFont(Typography.mono())
        p.drawText(QRectF(card.left() + 16, btn.bottom() + 10, 340, 20), Qt.AlignmentFlag.AlignVCenter, res_txt)

        # Drop position
        if self.practice_phase in (0, 1):
            tx, ty, bs = 610.0, 116.0, BuddyState.THINKING if self.practice_phase == 1 else BuddyState.IDLE
        elif self.practice_phase in (2, 3):
            tx, ty, bs = 316.0, 77.0, BuddyState.WORKING
        else:
            tx, ty, bs = 462.0, 83.0, BuddyState.DONE if self.practice_phase == 5 else BuddyState.WORKING

        p.save()
        p.translate(tx - 4, ty - 4)
        p.scale(1.4, 1.4)
        drop = build_drop_path(28.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(Gradient.body(bs, 0, 0, 28, 28, False)))
        p.drawPath(drop)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 240), 1.6))
        p.drawPath(drop)
        p.restore()


class OnboardingWindow(QWidget):
    """Exact 720x700 Onboarding wizard."""

    finished = pyqtSignal()

    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.setWindowTitle("Welcome to Freefall")
        self.setFixedSize(720, 700)
        self._step_idx = 0

        self._build_ui()
        self.state.changed.connect(self._refresh)
        self.state.speechStatusChanged.connect(self._refresh_speech)
        self.state.ttsStatusChanged.connect(self._refresh_tts)
        self.state.modelsFetched.connect(self._on_models_fetched)
        self._go_step(0)

    def _build_ui(self) -> None:
        dark = is_dark_mode()
        self.setStyleSheet(f"OnboardingWindow {{ background: {OB.surface.css(dark)}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Top bar
        top = QWidget()
        tl = QHBoxLayout(top)
        tl.setContentsMargins(28, 22, 28, 12)
        tl.setSpacing(10)
        tl.addWidget(DropMark(20))
        brand = QLabel("Freefall")
        brand.setFont(Typography.title())
        brand.setStyleSheet(f"color: {OB.ink.css(dark)};")
        tl.addWidget(brand)
        tl.addStretch(1)

        self._tab_pills: list[QLabel] = []
        for _idx, name in enumerate(("1  Agent", "2  Permissions", "3  Voice"), start=1):
            pill = QLabel(name)
            pill.setFont(Typography.caption())
            pill.setFixedHeight(26)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            tl.addWidget(pill)
            self._tab_pills.append(pill)
        root.addWidget(top)

        # Sky banner
        self._banner = SkyBanner(self.state)
        root.addWidget(self._banner)

        # Scrollable step content
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("background: transparent;")
        content = QWidget()
        cl = QVBoxLayout(content)
        cl.setContentsMargins(40, 18, 40, 14)
        cl.setSpacing(12)

        self._pos_lbl = QLabel()
        self._pos_lbl.setFont(Typography.caption())
        self._pos_lbl.setStyleSheet(f"color: {OB.accentText.css(dark)};")
        cl.addWidget(self._pos_lbl)

        self._h1 = QLabel()
        self._h1.setFont(Typography.display())
        self._h1.setStyleSheet(f"color: {OB.ink.css(dark)};")
        cl.addWidget(self._h1)

        self._sub = QLabel()
        self._sub.setFont(Typography.body())
        self._sub.setWordWrap(True)
        self._sub.setStyleSheet(f"color: {OB.ink2.css(dark)};")
        cl.addWidget(self._sub)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_agent_page(dark))
        self._stack.addWidget(self._build_share_page(dark))
        self._stack.addWidget(self._build_perms_page(dark))
        self._stack.addWidget(self._build_voice_page(dark))
        self._stack.addWidget(self._build_practice_page(dark))
        cl.addWidget(self._stack, 1)

        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        # Divider + Footer
        div = QFrame()
        div.setFixedHeight(1)
        div.setStyleSheet(f"background: {OB.line.css(dark)};")
        root.addWidget(div)

        ftr = QWidget()
        fl = QHBoxLayout(ftr)
        fl.setContentsMargins(40, 14, 40, 14)
        self._back_btn = secondary_button("Back")
        self._back_btn.clicked.connect(self._on_back)
        fl.addWidget(self._back_btn)
        fl.addStretch(1)
        self._skip_btn = QPushButton("Skip")
        self._skip_btn.setFlat(True)
        self._skip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._skip_btn.setStyleSheet(
            f"color: {OB.ink2.css(dark)}; background: transparent; border: none; font-size: 13px;"
        )
        self._skip_btn.clicked.connect(self._on_skip)
        fl.addWidget(self._skip_btn)

        self._primary_btn = QPushButton("Continue")
        self._primary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._primary_btn.setFixedHeight(38)
        self._primary_btn.setStyleSheet(
            f"QPushButton {{ color: white; background: {OB.action.css(dark)}; border: none; "
            f"border-radius: 10px; padding: 0 20px; font-size: 13.5px; font-weight: 700; }}"
        )
        self._primary_btn.clicked.connect(self._on_next)
        fl.addWidget(self._primary_btn)
        root.addWidget(ftr)

    def _build_agent_page(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 6, 0, 0)
        l.setSpacing(12)

        # Provider selector pills
        prov_row = QHBoxLayout()
        prov_row.setSpacing(6)
        self._prov_btns: dict[str, QPushButton] = {}
        for name in ("OpenAI", "Anthropic", "Gemini", "OpenRouter", "DeepSeek", "Local", "Demo"):
            b = QPushButton("Ollama" if name == "Local" else name)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(30)
            b.clicked.connect(lambda _=False, n=name: self.state.choose_model(n))
            prov_row.addWidget(b)
            self._prov_btns[name] = b
        l.addLayout(prov_row)

        # Key, Base URL & Model card
        card = QFrame()
        card.setStyleSheet(
            f"QFrame {{ background: {OB.card.css(dark)}; border-radius: 14px; border: 1px solid {OB.line.css(dark)}; }}"
        )
        cl = QVBoxLayout(card)
        cl.setContentsMargins(14, 14, 14, 14)
        cl.setSpacing(10)

        # Base URL row (for all non-scripted agents)
        self._url_row = QWidget()
        url_l = QHBoxLayout(self._url_row)
        url_l.setContentsMargins(0, 0, 0, 0)
        url_l.setSpacing(8)
        ulbl = QLabel("Base URL")
        ulbl.setFont(Typography.callout())
        ulbl.setStyleSheet(f"color: {OB.ink2.css(dark)}; border: none;")
        url_l.addWidget(ulbl)
        self._base_url_edit = QLineEdit(self.state.base_url_for())
        self._base_url_edit.setPlaceholderText("https://api.example.com/v1")
        self._base_url_edit.setFont(Typography.mono())
        self._base_url_edit.setFixedHeight(32)
        self._base_url_edit.editingFinished.connect(self._save_custom_url)
        url_l.addWidget(self._base_url_edit, 1)
        self._fetch_btn = secondary_button("Fetch models")
        self._fetch_btn.clicked.connect(self._on_fetch_models)
        url_l.addWidget(self._fetch_btn)
        cl.addWidget(self._url_row)

        self._key_row = QWidget()
        krl = QHBoxLayout(self._key_row)
        krl.setContentsMargins(0, 0, 0, 0)
        krl.setSpacing(8)
        self._key_edit = QLineEdit()
        self._key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_edit.setPlaceholderText("Paste your API key")
        self._key_edit.setFixedHeight(32)
        krl.addWidget(self._key_edit, 1)
        save_key_btn = secondary_button("Save key")
        save_key_btn.clicked.connect(self._save_key)
        krl.addWidget(save_key_btn)
        cl.addWidget(self._key_row)

        self._key_status = QLabel()
        self._key_status.setFont(Typography.caption())
        self._key_status.setStyleSheet(f"color: {OB.ok.css(dark)}; border: none;")
        cl.addWidget(self._key_status)

        self._fetch_status = QLabel()
        self._fetch_status.setFont(Typography.caption())
        self._fetch_status.setWordWrap(True)
        self._fetch_status.setStyleSheet(f"color: {OB.ink2.css(dark)}; border: none;")
        cl.addWidget(self._fetch_status)

        mrow = QHBoxLayout()
        mlbl = QLabel("Model")
        mlbl.setFont(Typography.callout())
        mlbl.setStyleSheet(f"color: {OB.ink2.css(dark)}; border: none;")
        mrow.addWidget(mlbl)
        self._model_combo = QComboBox()
        self._model_combo.setEditable(True)
        self._model_combo.setFont(Typography.mono())
        self._model_combo.setFixedHeight(30)
        if self.state.model:
            self._model_combo.setCurrentText(self.state.model)
        self._model_combo.currentTextChanged.connect(self._on_model_combo_changed)
        mrow.addWidget(self._model_combo, 1)
        cl.addLayout(mrow)

        self._data_line = QLabel()
        self._data_line.setFont(Typography.label())
        self._data_line.setStyleSheet(f"color: {OB.ink.css(dark)}; border: none;")
        cl.addWidget(self._data_line)

        l.addWidget(card)
        l.addStretch(1)
        return w

    def _build_share_page(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 6, 0, 0)
        l.setSpacing(12)

        self._share_txt = QLabel(self.state.disclosure_text)
        self._share_txt.setFont(Typography.body())
        self._share_txt.setWordWrap(True)
        self._share_txt.setStyleSheet(f"color: {OB.ink.css(dark)};")
        l.addWidget(self._share_txt)

        row = QHBoxLayout()
        row.setSpacing(10)
        lbl = QLabel("Capture:")
        lbl.setFont(Typography.callout())
        lbl.setStyleSheet(f"color: {OB.ink2.css(dark)};")
        row.addWidget(lbl)
        self._cap_combo = QComboBox()
        self._cap_combo.addItem("Whole screen", "screen")
        self._cap_combo.addItem("Private mode (one app)", "app")
        self._cap_combo.currentIndexChanged.connect(self._on_cap_changed)
        row.addWidget(self._cap_combo)

        self._priv_combo = QComboBox()
        for app_name in list_open_apps():
            self._priv_combo.addItem(app_name)
        self._priv_combo.currentTextChanged.connect(self._on_priv_app_changed)
        row.addWidget(self._priv_combo)
        row.addStretch(1)
        l.addLayout(row)

        l.addStretch(1)
        return w

    def _build_perms_page(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 6, 0, 0)
        l.setSpacing(10)
        for title, desc in (
            ("Act (X11 / XTest)", "Lets Drive mode click and type when you allow it."),
            ("See (Screen Capture)", "Captures your screen locally before sending frames to your model."),
            ("Hear (Microphone)", "Optional: lets you hold Ctrl+Space to talk."),
        ):
            card = QFrame()
            card.setStyleSheet(
                f"QFrame {{ background: {OB.card.css(dark)}; border-radius: 12px; border: 1px solid {OB.line.css(dark)}; }}"
            )
            cl = QHBoxLayout(card)
            cl.setContentsMargins(14, 10, 14, 10)
            col = QVBoxLayout()
            t1 = QLabel(title)
            t1.setFont(Typography.headline())
            t1.setStyleSheet(f"color: {OB.ink.css(dark)}; border: none;")
            t2 = QLabel(desc)
            t2.setFont(Typography.callout())
            t2.setStyleSheet(f"color: {OB.ink2.css(dark)}; border: none;")
            col.addWidget(t1)
            col.addWidget(t2)
            cl.addLayout(col, 1)
            ok = QLabel("✓ Ready")
            ok.setFont(Typography.label())
            ok.setStyleSheet(f"color: {OB.ok.css(dark)}; border: none;")
            cl.addWidget(ok)
            l.addWidget(card)
        l.addStretch(1)
        return w

    def _build_voice_page(self, dark: bool) -> QWidget:
        outer = QWidget()
        ol = QVBoxLayout(outer)
        ol.setContentsMargins(0, 6, 0, 0)
        ol.setSpacing(10)

        top = QHBoxLayout()
        top.setSpacing(8)
        t1 = QLabel("Hold")
        t1.setFont(Typography.title())
        t1.setStyleSheet(f"color: {OB.ink.css(dark)};")
        top.addWidget(t1)
        top.addWidget(Keycap("Ctrl + Space"))
        t2 = QLabel("to talk, in any app.")
        t2.setFont(Typography.title())
        t2.setStyleSheet(f"color: {OB.ink.css(dark)};")
        top.addWidget(t2)
        top.addStretch(1)
        ol.addLayout(top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        w = QWidget()
        w.setStyleSheet("background: transparent;")
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 0, 4, 0)
        l.setSpacing(10)

        self._speech_box = QFrame()
        self._speech_box.setStyleSheet(
            f"QFrame {{ background: {OB.card.css(dark)}; border-radius: 14px; border: 1px solid {OB.line.css(dark)}; }}"
        )
        self._speech_lay = QVBoxLayout(self._speech_box)
        self._speech_lay.setContentsMargins(12, 8, 12, 8)
        self._speech_lay.setSpacing(6)
        l.addWidget(self._speech_box)

        tts_hdr = QLabel("Text to speech (TTS)")
        tts_hdr.setFont(Typography.label())
        tts_hdr.setStyleSheet(f"color: {OB.ink2.css(dark)};")
        l.addWidget(tts_hdr)

        self._tts_box = QFrame()
        self._tts_box.setStyleSheet(
            f"QFrame {{ background: {OB.card.css(dark)}; border-radius: 14px; border: 1px solid {OB.line.css(dark)}; }}"
        )
        self._tts_lay = QVBoxLayout(self._tts_box)
        self._tts_lay.setContentsMargins(12, 8, 12, 8)
        self._tts_lay.setSpacing(6)
        l.addWidget(self._tts_box)

        speak_row = QHBoxLayout()
        sl = QLabel("Also speak replies (answers are always written on screen)")
        sl.setFont(Typography.body())
        sl.setStyleSheet(f"color: {OB.ink.css(dark)};")
        speak_row.addWidget(sl, 1)
        self._voice_sw = CanopySwitch(self.state.voice_on)
        self._voice_sw.toggledValue.connect(self._toggle_voice)
        speak_row.addWidget(self._voice_sw)
        test_btn = secondary_button("Play a test reply")
        test_btn.clicked.connect(lambda: self.state.speak_text("Freefall is ready."))
        speak_row.addWidget(test_btn)
        l.addLayout(speak_row)

        l.addStretch(1)
        scroll.setWidget(w)
        ol.addWidget(scroll, 1)
        self._refresh_speech()
        self._refresh_tts()
        return outer

    def _build_practice_page(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(0, 6, 0, 0)
        l.setSpacing(12)
        p1 = QLabel(
            "Click Try it to watch the Drop fly to a search field, type a name, and finish — without touching your real mouse."
        )
        p1.setFont(Typography.body())
        p1.setWordWrap(True)
        p1.setStyleSheet(f"color: {OB.ink2.css(dark)};")
        l.addWidget(p1)
        try_btn = secondary_button("Try it")
        try_btn.clicked.connect(self._banner.run_practice)
        l.addWidget(try_btn, 0, Qt.AlignmentFlag.AlignLeft)
        l.addStretch(1)
        return w

    def _save_custom_url(self) -> None:
        self.state.set_base_url(self.state.provider, self._base_url_edit.text())

    def _on_fetch_models(self) -> None:
        self.state.fetch_models(self.state.provider, self._base_url_edit.text(), self._key_edit.text())

    def _on_models_fetched(self) -> None:
        dark = is_dark_mode()
        st = self.state.fetch_status
        if st == "fetching":
            self._fetch_btn.setEnabled(False)
            self._fetch_status.setVisible(True)
            self._fetch_status.setStyleSheet(f"color: {OB.ink2.css(dark)}; border: none;")
            self._fetch_status.setText("Fetching models…")
            return
        self._fetch_btn.setEnabled(True)
        if st == "ok":
            self._model_combo.blockSignals(True)
            self._model_combo.clear()
            self._model_combo.addItems(self.state.fetched_models)
            self._model_combo.setCurrentText(self.state.model)
            self._model_combo.blockSignals(False)
            self._fetch_status.setVisible(True)
            self._fetch_status.setStyleSheet(f"color: {OB.ok.css(dark)}; border: none;")
            self._fetch_status.setText(
                f"✓ Found {len(self.state.fetched_models)} models — select one and click Continue."
            )
        elif st == "error":
            self._fetch_status.setVisible(True)
            self._fetch_status.setStyleSheet(f"color: {Palette.cutaway.css(dark)}; border: none;")
            self._fetch_status.setText(f"Could not fetch models: {self.state.fetch_error or 'error'}")

    def _save_key(self) -> None:
        p = provider_named(self.state.provider)
        if p.key_account and self._key_edit.text().strip():
            self.state.save_key(p.key_account, self._key_edit.text().strip())
            self._key_edit.clear()

    def _on_model_combo_changed(self, txt: str) -> None:
        t = txt.strip()
        if t:
            self.state.model = t
            self.state.save_settings()

    def _on_cap_changed(self) -> None:
        self.state.capture_mode = self._cap_combo.currentData()
        self._priv_combo.setVisible(self.state.capture_mode == "app")
        self.state.save_settings()
        self._banner.update()

    def _on_priv_app_changed(self, text: str) -> None:
        self.state.private_app = text
        self.state.save_settings()
        self._banner.update()

    def _toggle_voice(self, on: bool) -> None:
        self.state.voice_on = on
        self.state.save_settings()

    def _go_step(self, idx: int) -> None:
        self._step_idx = max(0, min(len(STEPS) - 1, idx))
        step = STEPS[self._step_idx]
        self._stack.setCurrentIndex(self._step_idx)
        title, sub = STEP_TITLES[step]
        self._h1.setText(title)
        self._sub.setText(sub)
        if step in ("share", "permissions", "practice"):
            self._banner.set_mode(step)
        else:
            self._banner.set_mode("none")

        if step == "voice":
            self.state.refresh_speech_models()
            self.state.refresh_tts_models()
        self._refresh()

    def _on_back(self) -> None:
        if self._step_idx > 0:
            self._go_step(self._step_idx - 1)

    def _on_skip(self) -> None:
        step = STEPS[self._step_idx]
        if step == "agent":
            self._go_step(1)  # share gate
        elif step == "voice":
            self._go_step(4)  # practice

    def _on_next(self) -> None:
        step = STEPS[self._step_idx]
        if step == "agent" and not provider_named(self.state.provider).scripted:
            self._save_custom_url()
            if self._key_edit.text().strip():
                self._save_key()
            m = self._model_combo.currentText().strip()
            if m:
                self.state.model = m
                self.state.save_settings()
        if step == "share":
            self.state.accept_disclosure()
        if self._step_idx < len(STEPS) - 1:
            self._go_step(self._step_idx + 1)
        else:
            self.state.onboarded = True
            self.state.save_settings()
            self.hide()
            self.finished.emit()

    def _refresh(self) -> None:
        dark = is_dark_mode()
        step = STEPS[self._step_idx]
        tab_idx = 0 if step in ("agent", "share") else 1 if step == "permissions" else 2 if step == "voice" else 3
        self._pos_lbl.setText("Practice, optional" if step == "practice" else f"Step {tab_idx + 1} of 3")

        for i, pill in enumerate(self._tab_pills):
            active = i == tab_idx
            done = i < tab_idx
            bg = OB.action.css(dark) if active else OB.card.css(dark)
            fg = "white" if active else (OB.ok.css(dark) if done else OB.ink2.css(dark))
            pill.setStyleSheet(
                f"QLabel {{ color: {fg}; background: {bg}; border-radius: 13px; padding: 0 12px; font-weight: 600; }}"
            )

        self._back_btn.setVisible(self._step_idx > 0)
        self._skip_btn.setVisible(step in ("agent", "voice"))
        self._primary_btn.setText({"share": "I understand", "practice": "Done"}.get(step, "Continue"))

        # Agent step controls
        p = provider_named(self.state.provider)
        for name, b in self._prov_btns.items():
            sel = name == self.state.provider
            b.setStyleSheet(
                f"QPushButton {{ color: {'white' if sel else OB.ink.css(dark)}; "
                f"background: {OB.action.css(dark) if sel else OB.surface.css(dark)}; "
                f"border: 1px solid {OB.line.css(dark)}; border-radius: 15px; padding: 0 10px; font-weight: {'600' if sel else '400'}; }}"
            )
        has_endpoint = not p.scripted and bool(p.default_base_url)
        self._url_row.setVisible(has_endpoint)
        if has_endpoint:
            expected_url = self.state.base_url_for(p.name)
            if self._base_url_edit.text() != expected_url:
                self._base_url_edit.setText(expected_url)
        self._fetch_status.setVisible(has_endpoint and bool(self.state.fetch_status))
        self._key_row.setVisible(p.key_account is not None)
        saved = self.state.key_is_saved(p.key_account)
        self._key_status.setVisible(p.key_account is not None and saved)
        self._key_status.setText(f"✓ {p.key_account} saved" if saved else "")
        if self._model_combo.currentText() != self.state.model:
            self._model_combo.blockSignals(True)
            self._model_combo.setCurrentText(self.state.model)
            self._model_combo.blockSignals(False)
        self._data_line.setText(self.state.sending_text)
        self._share_txt.setText(self.state.disclosure_text)
        self._priv_combo.setVisible(self.state.capture_mode == "app")

    def _refresh_speech(self) -> None:
        dark = is_dark_mode()
        while self._speech_lay.count():
            it = self._speech_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        for m in LOCAL_SPEECH_MODELS:
            mid = m["id"]
            st = self.state.speech_states.get(mid, "missing")
            in_use = self.state.speech_model == mid and st == "ready"
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(4, 4, 4, 4)
            col = QVBoxLayout()
            t1 = QLabel(f"{m['name']}  ·  {'Recommended · ' if m.get('recommended') else ''}{m['size']}")
            t1.setFont(Typography.label())
            t1.setStyleSheet(f"color: {OB.ink.css(dark)}; border: none;")
            col.addWidget(t1)
            if st == "failed" and self.state.speech_errors.get(mid):
                t2 = QLabel(self.state.speech_errors[mid])
                t2.setStyleSheet(f"color: {Palette.cutaway.css(dark)}; border: none;")
            else:
                t2 = QLabel(m["note"])
                t2.setStyleSheet(f"color: {OB.ink2.css(dark)}; border: none;")
            t2.setFont(Typography.caption())
            t2.setWordWrap(True)
            col.addWidget(t2)
            rl.addLayout(col, 1)

            if st == "downloading":
                pct = int(self.state.speech_progress.get(mid, 0.0) * 100)
                bar = QProgressBar()
                bar.setFixedWidth(110)
                bar.setValue(pct)
                rl.addWidget(bar)
                cb = secondary_button("Cancel")
                cb.clicked.connect(self.state.cancel_speech_install)
                rl.addWidget(cb)
            elif st == "ready":
                if in_use:
                    lbl = QLabel("✓ In use")
                    lbl.setStyleSheet(f"color: {OB.ok.css(dark)}; font-weight: 600; border: none;")
                    rl.addWidget(lbl)
                else:
                    ub = secondary_button("Use")
                    ub.clicked.connect(lambda _=False, x=mid: self._use_speech(x))
                    rl.addWidget(ub)
            else:
                db = secondary_button("Try again" if st == "failed" else "Download")
                db.setEnabled(self.state.speech_working is None)
                db.clicked.connect(lambda _=False, x=mid: self.state.install_speech_model(x))
                rl.addWidget(db)
            self._speech_lay.addWidget(row)

        # Cloud option
        cloud_row = QWidget()
        crl = QHBoxLayout(cloud_row)
        crl.setContentsMargins(4, 4, 4, 4)
        ccol = QVBoxLayout()
        ct1 = QLabel("Cloud")
        ct1.setFont(Typography.label())
        ct1.setStyleSheet(f"color: {OB.ink.css(dark)}; border: none;")
        ct2 = QLabel("No download. Your voice goes with your request, to the companies you agreed to.")
        ct2.setFont(Typography.caption())
        ct2.setWordWrap(True)
        ct2.setStyleSheet(f"color: {OB.ink2.css(dark)}; border: none;")
        ccol.addWidget(ct1)
        ccol.addWidget(ct2)
        crl.addLayout(ccol, 1)
        if not self.state.speech_model:
            clbl = QLabel("✓ In use")
            clbl.setStyleSheet(f"color: {OB.ok.css(dark)}; font-weight: 600; border: none;")
            crl.addWidget(clbl)
        else:
            cub = secondary_button("Use")
            cub.clicked.connect(lambda: self._use_speech(""))
            crl.addWidget(cub)
        self._speech_lay.addWidget(cloud_row)

    def _use_speech(self, mid: str) -> None:
        self.state.speech_model = mid
        self.state.save_settings()
        self._refresh_speech()

    def _refresh_tts(self) -> None:
        dark = is_dark_mode()
        while self._tts_lay.count():
            it = self._tts_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

        for m in LOCAL_TTS_MODELS:
            mid = m["id"]
            st = self.state.tts_states.get(mid, "missing")
            in_use = self.state.tts_model == mid and st == "ready"
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(4, 4, 4, 4)
            col = QVBoxLayout()
            t1 = QLabel(f"{m['name']}  ·  {m['size']}")
            t1.setFont(Typography.label())
            t1.setStyleSheet(f"color: {OB.ink.css(dark)}; border: none;")
            col.addWidget(t1)
            if st == "failed" and self.state.tts_errors.get(mid):
                t2 = QLabel(self.state.tts_errors[mid])
                t2.setStyleSheet(f"color: {Palette.cutaway.css(dark)}; border: none;")
                t2.setFont(Typography.caption())
                t2.setWordWrap(True)
                col.addWidget(t2)
            rl.addLayout(col, 1)

            if st == "downloading":
                pct = int(self.state.tts_progress.get(mid, 0.0) * 100)
                bar = QProgressBar()
                bar.setFixedWidth(110)
                bar.setValue(pct)
                rl.addWidget(bar)
                plbl = QLabel(f"{pct}%")
                plbl.setFont(Typography.caption())
                plbl.setStyleSheet(f"color: {OB.ink2.css(dark)}; border: none;")
                rl.addWidget(plbl)
                cb = secondary_button("Cancel")
                cb.clicked.connect(self.state.cancel_tts_install)
                rl.addWidget(cb)
            elif st == "ready":
                if in_use:
                    lbl = QLabel("✓ In use")
                    lbl.setStyleSheet(f"color: {OB.ok.css(dark)}; font-weight: 600; border: none;")
                    rl.addWidget(lbl)
                else:
                    ub = secondary_button("Use")
                    ub.clicked.connect(lambda _=False, x=mid: self._use_tts(x))
                    rl.addWidget(ub)
            else:
                db = secondary_button("Try again" if st == "failed" else "Download")
                db.setEnabled(self.state.tts_working is None)
                db.clicked.connect(lambda _=False, x=mid: self.state.install_tts_model(x))
                rl.addWidget(db)
            self._tts_lay.addWidget(row)

    def _use_tts(self, mid: str) -> None:
        self.state.tts_model = mid
        self.state.save_settings()
        self._refresh_tts()
