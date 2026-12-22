"""Settings window: exact port of SettingsView.swift (700 x 520)."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .components import CanopySwitch, DropMark, Keycap, ModeSegments, secondary_button
from .state import LOCAL_SPEECH_MODELS, LOCAL_TTS_MODELS, PROVIDERS, AppState, provider_named
from .theme import Palette, Radius, Typography, is_dark_mode
from .popover_window import WindowPicker


PANES = ["General", "Voice", "Models", "Safety", "Shortcuts", "Privacy", "About"]


def _section_card(title: str, dark: bool) -> tuple[QWidget, QVBoxLayout]:
    wrap = QWidget()
    wl = QVBoxLayout(wrap)
    wl.setContentsMargins(0, 0, 0, 0)
    wl.setSpacing(6)
    hdr = QLabel(title)
    hdr.setFont(Typography.caption())
    hdr.setStyleSheet(f"color: {Palette.ink3.css(dark)};")
    wl.addWidget(hdr)

    card = QFrame()
    card.setStyleSheet(
        f"QFrame {{ background: {Palette.surface.css(dark)}; border: 1px solid {Palette.hairline.css(dark)}; "
        f"border-radius: {Radius.card}px; }}"
    )
    cl = QVBoxLayout(card)
    cl.setContentsMargins(14, 12, 14, 12)
    cl.setSpacing(10)
    wl.addWidget(card)
    return wrap, cl


def _toggle_row(title: str, subtitle: str | None, checked: bool, on_toggle, dark: bool) -> QWidget:
    row = QWidget()
    rl = QHBoxLayout(row)
    rl.setContentsMargins(0, 0, 0, 0)
    rl.setSpacing(12)
    col = QVBoxLayout()
    col.setSpacing(2)
    t = QLabel(title)
    t.setFont(Typography.body())
    t.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
    col.addWidget(t)
    if subtitle:
        s = QLabel(subtitle)
        s.setFont(Typography.callout())
        s.setWordWrap(True)
        s.setStyleSheet(f"color: {Palette.ink2.css(dark)}; border: none;")
        col.addWidget(s)
    rl.addLayout(col, 1)
    sw = CanopySwitch(checked)
    sw.toggledValue.connect(on_toggle)
    rl.addWidget(sw)
    return row


class SettingsWindow(QWidget):
    """Exact 700x520 Settings window with 7 panes."""

    def __init__(self, state: AppState) -> None:
        super().__init__()
        self.state = state
        self.setWindowTitle("Freefall Settings")
        self.setFixedSize(700, 520)
        self._build_ui()
        self.state.changed.connect(self._refresh)
        self.state.modelsFetched.connect(self._on_models_fetched)
        self.state.speechStatusChanged.connect(self._refresh_speech)
        self.state.ttsStatusChanged.connect(self._refresh_tts)
        self.state.refresh_speech_models()
        self.state.refresh_tts_models()

    def _build_ui(self) -> None:
        dark = is_dark_mode()
        self.setStyleSheet(f"SettingsWindow {{ background: {Palette.surfaceSunken.css(dark)}; }}")

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Sidebar (170px)
        self._sidebar = QListWidget()
        self._sidebar.setFixedWidth(170)
        self._sidebar.setStyleSheet(
            f"QListWidget {{ background: {Palette.surface.css(dark)}; border: none; "
            f"border-right: 1px solid {Palette.hairline.css(dark)}; padding: 12px 8px; }}"
            f"QListWidget::item {{ padding: 7px 10px; border-radius: 7px; color: {Palette.ink.css(dark)}; }}"
            f"QListWidget::item:selected {{ background: {Palette.canopySoft.css(dark)}; color: {Palette.canopy.css(dark)}; font-weight: 600; }}"
        )
        for p in PANES:
            self._sidebar.addItem(QListWidgetItem(p))
        self._sidebar.setCurrentRow(0)
        self._sidebar.currentRowChanged.connect(self._on_pane_changed)
        root.addWidget(self._sidebar)

        # Detail area
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        self._pane_title = QLabel("General")
        self._pane_title.setFont(Typography.title())
        self._pane_title.setContentsMargins(20, 14, 20, 10)
        self._pane_title.setStyleSheet(f"color: {Palette.ink.css(dark)};")
        rl.addWidget(self._pane_title)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._scroll_wrap(self._build_general(dark)))
        self._stack.addWidget(self._scroll_wrap(self._build_voice(dark)))
        self._stack.addWidget(self._scroll_wrap(self._build_models(dark)))
        self._stack.addWidget(self._scroll_wrap(self._build_safety(dark)))
        self._stack.addWidget(self._scroll_wrap(self._build_shortcuts(dark)))
        self._stack.addWidget(self._scroll_wrap(self._build_privacy(dark)))
        self._stack.addWidget(self._scroll_wrap(self._build_about(dark)))
        rl.addWidget(self._stack, 1)
        root.addWidget(right, 1)

    @staticmethod
    def _scroll_wrap(w: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setFrameShape(QFrame.Shape.NoFrame)
        sc.setStyleSheet("background: transparent;")
        sc.setWidget(w)
        return sc

    def _on_pane_changed(self, idx: int) -> None:
        if 0 <= idx < len(PANES):
            self._pane_title.setText(PANES[idx])
            self._stack.setCurrentIndex(idx)

    def _build_general(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(20, 4, 20, 20)
        l.setSpacing(16)

        # Behaviour
        beh_w, beh_l = _section_card("Behaviour", dark)
        self._mode_seg = ModeSegments(self.state.mode, self.state.drive_consent)
        self._mode_seg.modeChanged.connect(self.state.set_mode)
        beh_l.addWidget(self._mode_seg)

        sp_row = QHBoxLayout()
        sp_lbl = QLabel("Speed")
        sp_lbl.setFont(Typography.body())
        sp_lbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        sp_row.addWidget(sp_lbl)
        sp_row.addStretch(1)
        c_lbl = QLabel("Careful")
        c_lbl.setFont(Typography.caption())
        c_lbl.setStyleSheet(f"color: {Palette.ink3.css(dark)}; border: none;")
        sp_row.addWidget(c_lbl)
        sp_slider = QSlider(Qt.Orientation.Horizontal)
        sp_slider.setRange(0, 2)
        sp_slider.setValue(int(round(self.state.speed * 2)))
        sp_slider.setFixedWidth(150)
        sp_slider.valueChanged.connect(lambda v: self._set_speed(v / 2.0))
        sp_row.addWidget(sp_slider)
        f_lbl = QLabel("Fast")
        f_lbl.setFont(Typography.caption())
        f_lbl.setStyleSheet(f"color: {Palette.ink3.css(dark)}; border: none;")
        sp_row.addWidget(f_lbl)
        beh_l.addLayout(sp_row)

        beh_l.addWidget(_toggle_row("Show the buddy", None, self.state.show_buddy, self.state.set_show_buddy, dark))
        beh_l.addWidget(
            _toggle_row(
                "Follow my cursor when idle", None, self.state.follow_cursor, self.state.set_follow_cursor, dark
            )
        )
        l.addWidget(beh_w)

        # Drawing on screen
        drw_w, drw_l = _section_card("Drawing on screen", dark)
        drw_l.addWidget(
            _toggle_row(
                "Let Freefall draw on my screen",
                "Boxes, arrows, numbered steps, notes and written answers. Esc clears them; click one to dismiss it.",
                self.state.drawing_on,
                self.state.set_drawing_on,
                dark,
            )
        )
        drw_l.addWidget(
            _toggle_row(
                "Let the model see its drawings",
                "On: the drawings are in the screenshots, so the model can check where it drew.",
                self.state.drawings_visible,
                self._set_drawings_visible,
                dark,
            )
        )
        ps_row = QHBoxLayout()
        ps_lbl = QLabel("Pointer speed")
        ps_lbl.setFont(Typography.body())
        ps_lbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        ps_row.addWidget(ps_lbl)
        ps_row.addStretch(1)
        ps_combo = QComboBox()
        for k, t in (("slow", "Slow"), ("normal", "Normal"), ("fast", "Fast")):
            ps_combo.addItem(t, k)
        ps_combo.setCurrentIndex({"slow": 0, "normal": 1, "fast": 2}.get(self.state.cursor_speed, 1))
        ps_combo.currentIndexChanged.connect(lambda i: self.state.set_cursor_speed(ps_combo.itemData(i)))
        ps_row.addWidget(ps_combo)
        drw_l.addLayout(ps_row)
        l.addWidget(drw_w)

        # Brain
        br_w, br_l = _section_card("Brain", dark)
        url_row = QHBoxLayout()
        ul = QLabel("Brain URL")
        ul.setFont(Typography.body())
        ul.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        url_row.addWidget(ul)
        url_row.addStretch(1)
        self._url_edit = QLineEdit(self.state.brain_url)
        self._url_edit.setFont(Typography.mono())
        self._url_edit.setFixedWidth(220)
        self._url_edit.editingFinished.connect(self._save_brain_url)
        url_row.addWidget(self._url_edit)
        br_l.addLayout(url_row)
        br_l.addWidget(
            _toggle_row(
                "Start the brain automatically",
                "When nothing answers at a local brain URL, Freefall starts one with your model and keys.",
                self.state.auto_start_brain,
                self._set_auto_start,
                dark,
            )
        )
        l.addWidget(br_w)

        # Setup
        set_w, set_l = _section_card("Setup", dark)
        ob_row = QHBoxLayout()
        ol = QLabel("Onboarding")
        ol.setFont(Typography.body())
        ol.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        ob_row.addWidget(ol)
        ob_row.addStretch(1)
        ob_btn = secondary_button("Run onboarding again")
        ob_btn.clicked.connect(lambda: (self.hide(), self.state.openOnboardingRequested.emit()))
        ob_row.addWidget(ob_btn)
        set_l.addLayout(ob_row)
        l.addWidget(set_w)

        l.addStretch(1)
        return w

    def _build_voice(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(20, 4, 20, 20)
        l.setSpacing(16)

        v_w, v_l = _section_card("Spoken replies", dark)
        v_l.addWidget(
            _toggle_row(
                "Speak replies",
                "Off by default. Answers are always written on screen; this reads them out loud too.",
                self.state.voice_on,
                self._set_voice_on,
                dark,
            )
        )
        test_btn = secondary_button("Play a test reply")
        test_btn.clicked.connect(lambda: self.state.speak_text("Freefall is ready."))
        v_l.addWidget(test_btn, 0, Qt.AlignmentFlag.AlignLeft)
        l.addWidget(v_w)

        tts_w, tts_l = _section_card("Text to speech (TTS)", dark)
        self._tts_lay = tts_l
        l.addWidget(tts_w)

        stt_w, stt_l = _section_card("Speech to text", dark)
        self._stt_lay = stt_l
        l.addWidget(stt_w)
        l.addStretch(1)
        self._refresh_tts()
        self._refresh_speech()
        return w

    def _use_tts(self, mid: str) -> None:
        self.state.tts_model = mid
        self.state.save_settings()
        self._refresh_tts()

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
            row_w = QWidget()
            row = QHBoxLayout(row_w)
            row.setContentsMargins(0, 2, 0, 2)
            col = QVBoxLayout()
            lbl = QLabel(f"{m['name']} ({m['size']})")
            lbl.setFont(Typography.body())
            lbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
            col.addWidget(lbl)
            if st == "failed" and self.state.tts_errors.get(mid):
                sub = QLabel(self.state.tts_errors[mid])
                sub.setStyleSheet(f"color: {Palette.cutaway.css(dark)}; border: none;")
                sub.setFont(Typography.caption())
                sub.setWordWrap(True)
                col.addWidget(sub)
            row.addLayout(col, 1)
            if st == "downloading":
                pct = int(self.state.tts_progress.get(mid, 0.0) * 100)
                bar = QProgressBar()
                bar.setFixedWidth(110)
                bar.setValue(pct)
                row.addWidget(bar)
                plbl = QLabel(f"{pct}%")
                plbl.setFont(Typography.caption())
                plbl.setStyleSheet(f"color: {Palette.ink2.css(dark)}; border: none;")
                row.addWidget(plbl)
                cb = secondary_button("Cancel")
                cb.clicked.connect(self.state.cancel_tts_install)
                row.addWidget(cb)
            elif st == "ready":
                if in_use:
                    ul = QLabel("✓ In use")
                    ul.setStyleSheet(f"color: {Palette.landed.css(dark)}; font-weight: 600; border: none;")
                    row.addWidget(ul)
                else:
                    ub = secondary_button("Use")
                    ub.clicked.connect(lambda _=False, x=mid: self._use_tts(x))
                    row.addWidget(ub)
            else:
                db = secondary_button("Try again" if st == "failed" else "Download")
                db.setEnabled(self.state.tts_working is None)
                db.clicked.connect(lambda _=False, x=mid: self.state.install_tts_model(x))
                row.addWidget(db)
            self._tts_lay.addWidget(row_w)

    def _use_speech(self, mid: str) -> None:
        self.state.speech_model = mid
        self.state.save_settings()
        self._refresh_speech()

    def _refresh_speech(self) -> None:
        dark = is_dark_mode()
        while self._stt_lay.count():
            it = self._stt_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for m in LOCAL_SPEECH_MODELS:
            mid = m["id"]
            st = self.state.speech_states.get(mid, "missing")
            in_use = self.state.speech_model == mid and st == "ready"
            row_w = QWidget()
            row = QHBoxLayout(row_w)
            row.setContentsMargins(0, 2, 0, 2)
            col = QVBoxLayout()
            lbl = QLabel(f"{m['name']} ({m['size']})")
            lbl.setFont(Typography.body())
            lbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
            col.addWidget(lbl)
            if st == "failed" and self.state.speech_errors.get(mid):
                sub = QLabel(self.state.speech_errors[mid])
                sub.setStyleSheet(f"color: {Palette.cutaway.css(dark)}; border: none;")
                sub.setFont(Typography.caption())
                sub.setWordWrap(True)
                col.addWidget(sub)
            row.addLayout(col, 1)
            if st == "downloading":
                bar = QProgressBar()
                bar.setFixedWidth(110)
                bar.setValue(int(self.state.speech_progress.get(mid, 0.0) * 100))
                row.addWidget(bar)
                cb = secondary_button("Cancel")
                cb.clicked.connect(self.state.cancel_speech_install)
                row.addWidget(cb)
            elif st == "ready":
                if in_use:
                    ul = QLabel("✓ In use")
                    ul.setStyleSheet(f"color: {Palette.landed.css(dark)}; font-weight: 600; border: none;")
                    row.addWidget(ul)
                else:
                    ub = secondary_button("Use")
                    ub.clicked.connect(lambda _=False, x=mid: self._use_speech(x))
                    row.addWidget(ub)
            else:
                db = secondary_button("Try again" if st == "failed" else "Download")
                db.setEnabled(self.state.speech_working is None)
                db.clicked.connect(lambda _=False, x=mid: self.state.install_speech_model(x))
                row.addWidget(db)
            self._stt_lay.addWidget(row_w)

        cw = QWidget()
        crow = QHBoxLayout(cw)
        crow.setContentsMargins(0, 2, 0, 2)
        clbl = QLabel("Cloud (no download)")
        clbl.setFont(Typography.body())
        clbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        crow.addWidget(clbl, 1)
        if not self.state.speech_model:
            ul = QLabel("✓ In use")
            ul.setStyleSheet(f"color: {Palette.landed.css(dark)}; font-weight: 600; border: none;")
            crow.addWidget(ul)
        else:
            ub = secondary_button("Use")
            ub.clicked.connect(lambda: self._use_speech(""))
            crow.addWidget(ub)
        self._stt_lay.addWidget(cw)

    def _build_models(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(20, 4, 20, 20)
        l.setSpacing(16)

        m_w, m_l = _section_card("Planner model", dark)
        prow = QHBoxLayout()
        plbl = QLabel("Provider")
        plbl.setFont(Typography.body())
        plbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        prow.addWidget(plbl)
        prow.addStretch(1)
        self._prov_combo = QComboBox()
        for p in PROVIDERS:
            self._prov_combo.addItem(p.name)
        self._prov_combo.setCurrentText(self.state.provider)
        self._prov_combo.currentTextChanged.connect(self.state.choose_model)
        prow.addWidget(self._prov_combo)
        m_l.addLayout(prow)

        self._custom_url_row = QWidget()
        curl = QHBoxLayout(self._custom_url_row)
        curl.setContentsMargins(0, 0, 0, 0)
        curl.setSpacing(8)
        culbl = QLabel("Base URL")
        culbl.setFont(Typography.body())
        culbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        curl.addWidget(culbl)
        self._custom_url_edit = QLineEdit(self.state.base_url_for())
        self._custom_url_edit.setPlaceholderText("https://api.example.com/v1")
        self._custom_url_edit.setFont(Typography.mono())
        self._custom_url_edit.editingFinished.connect(self._save_custom_url)
        curl.addWidget(self._custom_url_edit, 1)
        self._fetch_btn = secondary_button("Fetch models")
        self._fetch_btn.clicked.connect(self._on_fetch_models)
        curl.addWidget(self._fetch_btn)
        m_l.addWidget(self._custom_url_row)
        p_cur = provider_named(self.state.provider)
        self._custom_url_row.setVisible(not p_cur.scripted and bool(p_cur.default_base_url))

        self._fetch_status = QLabel()
        self._fetch_status.setFont(Typography.caption())
        self._fetch_status.setWordWrap(True)
        self._fetch_status.setStyleSheet(f"color: {Palette.ink2.css(dark)}; border: none;")
        self._fetch_status.setVisible(False)
        m_l.addWidget(self._fetch_status)

        mrow = QHBoxLayout()
        mlbl = QLabel("Model")
        mlbl.setFont(Typography.body())
        mlbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        mrow.addWidget(mlbl)
        mrow.addStretch(1)
        self._model_combo = QComboBox()
        self._model_combo.setEditable(True)
        self._model_combo.setFont(Typography.mono())
        self._model_combo.setFixedWidth(220)
        if self.state.model:
            self._model_combo.setCurrentText(self.state.model)
        self._model_combo.currentTextChanged.connect(self._save_model)
        mrow.addWidget(self._model_combo)
        m_l.addLayout(mrow)
        l.addWidget(m_w)

        k_w, k_l = _section_card("API Keys (stored locally with 0600 permissions)", dark)
        for p in PROVIDERS:
            if not p.key_account:
                continue
            kr = QHBoxLayout()
            kl = QLabel(p.name)
            kl.setFixedWidth(90)
            kl.setFont(Typography.body())
            kl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
            kr.addWidget(kl)
            ke = QLineEdit()
            ke.setEchoMode(QLineEdit.EchoMode.Password)
            ke.setPlaceholderText("Saved" if self.state.key_is_saved(p.key_account) else f"Paste {p.key_account}")
            kr.addWidget(ke, 1)
            sb = secondary_button("Save")
            sb.clicked.connect(lambda _=False, acc=p.key_account, ed=ke: self._save_api_key(acc, ed))
            kr.addWidget(sb)
            k_l.addLayout(kr)
        l.addWidget(k_w)
        l.addStretch(1)
        return w

    def _build_safety(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(20, 4, 20, 20)
        l.setSpacing(16)

        s_w, s_l = _section_card("Safety", dark)
        s_l.addWidget(
            _toggle_row(
                "Ask before sending, deleting, paying or entering a password",
                "Everything else runs without asking. Off: Freefall never asks.",
                self.state.confirm_risky,
                self._set_confirm_risky,
                dark,
            )
        )
        cd_row = QHBoxLayout()
        cd_lbl = QLabel("Countdown (seconds)")
        cd_lbl.setFont(Typography.body())
        cd_lbl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        cd_row.addWidget(cd_lbl)
        cd_row.addStretch(1)
        cd_spin = QSpinBox()
        cd_spin.setRange(1, 10)
        cd_spin.setValue(self.state.countdown)
        cd_spin.valueChanged.connect(self._set_countdown)
        cd_row.addWidget(cd_spin)
        s_l.addLayout(cd_row)

        s_l.addWidget(
            _toggle_row(
                "Allow Drive mode",
                "Drive uses your real mouse and keyboard. Press Esc twice to stop.",
                self.state.drive_consent,
                self._set_drive_consent,
                dark,
            )
        )
        stop_row = QHBoxLayout()
        sl1 = QLabel("Stop")
        sl1.setFont(Typography.body())
        sl1.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        sl2 = QLabel("Esc twice, always on")
        sl2.setFont(Typography.callout())
        sl2.setStyleSheet(f"color: {Palette.ink2.css(dark)}; border: none;")
        stop_row.addWidget(sl1)
        stop_row.addStretch(1)
        stop_row.addWidget(sl2)
        s_l.addLayout(stop_row)
        l.addWidget(s_w)
        l.addStretch(1)
        return w

    def _build_shortcuts(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(20, 4, 20, 20)
        l.setSpacing(16)
        sc_w, sc_l = _section_card("Keyboard shortcuts", dark)
        for name, val in (
            ("Hold to talk", self.state.talk_shortcut),
            ("Open Freefall", self.state.open_shortcut),
            ("Stop everything", "Esc twice"),
        ):
            row = QHBoxLayout()
            nl = QLabel(name)
            nl.setFont(Typography.body())
            nl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
            row.addWidget(nl)
            row.addStretch(1)
            row.addWidget(Keycap(val))
            sc_l.addLayout(row)
        l.addWidget(sc_w)
        l.addStretch(1)
        return w

    def _build_privacy(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(20, 4, 20, 20)
        l.setSpacing(16)
        p_w, p_l = _section_card("Capture & Memory", dark)
        cap_row = QHBoxLayout()
        cl = QLabel("Capture")
        cl.setFont(Typography.body())
        cl.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        cap_row.addWidget(cl)
        cap_row.addStretch(1)
        cap_c = QComboBox()
        cap_c.addItem("Whole screen", "screen")
        cap_c.addItem("Private mode (one app)", "app")
        cap_c.setCurrentIndex(1 if self.state.capture_mode == "app" else 0)
        cap_c.currentIndexChanged.connect(lambda i: self._set_capture(cap_c.itemData(i)))
        cap_row.addWidget(cap_c)
        p_l.addLayout(cap_row)

        app_row = QHBoxLayout()
        al = QLabel("Private app")
        al.setFont(Typography.body())
        al.setStyleSheet(f"color: {Palette.ink.css(dark)}; border: none;")
        app_row.addWidget(al)
        app_row.addStretch(1)
        app_c = WindowPicker(self.state)
        app_c.addItem(self.state.private_app or "Select a window…", self.state.private_app)
        app_c.setMinimumWidth(175)

        def sync_window():
            if not app_c.view().isVisible() and app_c.currentData() != self.state.private_app:
                app_c.clear()
                app_c.addItem(self.state.private_app or "Select a window…", self.state.private_app)

        self.state.changed.connect(sync_window)
        app_row.addWidget(app_c)
        p_l.addLayout(app_row)

        p_l.addWidget(
            _toggle_row(
                "Let Freefall remember",
                "Short facts from recent tasks stay on this machine.",
                self.state.remember_memory,
                self._set_remember,
                dark,
            )
        )
        l.addWidget(p_w)
        l.addStretch(1)
        return w

    def _build_about(self, dark: bool) -> QWidget:
        w = QWidget()
        l = QVBoxLayout(w)
        l.setContentsMargins(20, 4, 20, 20)
        l.setSpacing(12)
        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        hdr.addWidget(DropMark(28))
        col = QVBoxLayout()
        t = QLabel("Freefall for Linux")
        t.setFont(Typography.title())
        t.setStyleSheet(f"color: {Palette.ink.css(dark)};")
        v = QLabel("Version 0.2.0 · MIT License")
        v.setFont(Typography.callout())
        v.setStyleSheet(f"color: {Palette.ink2.css(dark)};")
        col.addWidget(t)
        col.addWidget(v)
        hdr.addLayout(col)
        hdr.addStretch(1)
        l.addLayout(hdr)
        l.addStretch(1)
        return w

    # MARK: Handlers
    def _set_speed(self, v: float) -> None:
        self.state.speed = v
        self.state.save_settings()

    def _set_drawings_visible(self, on: bool) -> None:
        self.state.drawings_visible = on
        self.state.save_settings()

    def _save_brain_url(self) -> None:
        self.state.brain_url = self._url_edit.text().strip()
        self.state.save_settings()

    def _set_auto_start(self, on: bool) -> None:
        self.state.auto_start_brain = on
        self.state.save_settings()

    def _set_voice_on(self, on: bool) -> None:
        self.state.voice_on = on
        self.state.save_settings()

    def _save_custom_url(self) -> None:
        self.state.set_base_url(self.state.provider, self._custom_url_edit.text())

    def _on_fetch_models(self) -> None:
        self.state.fetch_models(self.state.provider, self._custom_url_edit.text(), None)

    def _on_models_fetched(self) -> None:
        dark = is_dark_mode()
        st = self.state.fetch_status
        if st == "fetching":
            self._fetch_btn.setEnabled(False)
            self._fetch_status.setVisible(True)
            self._fetch_status.setStyleSheet(f"color: {Palette.ink2.css(dark)}; border: none;")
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
            self._fetch_status.setStyleSheet(f"color: {Palette.landed.css(dark)}; border: none;")
            self._fetch_status.setText(f"✓ Found {len(self.state.fetched_models)} models")
        elif st == "error":
            self._fetch_status.setVisible(True)
            self._fetch_status.setStyleSheet(f"color: {Palette.cutaway.css(dark)}; border: none;")
            self._fetch_status.setText(f"Could not fetch models: {self.state.fetch_error or 'error'}")

    def _save_model(self, txt: str = "") -> None:
        val = (txt or self._model_combo.currentText()).strip()
        if val:
            self.state.model = val
            self.state.save_settings()

    def _save_api_key(self, account: str, edit: QLineEdit) -> None:
        if edit.text().strip():
            self.state.save_key(account, edit.text().strip())
            edit.clear()
            edit.setPlaceholderText("Saved")

    def _set_confirm_risky(self, on: bool) -> None:
        self.state.confirm_risky = on
        self.state.save_settings()

    def _set_countdown(self, val: int) -> None:
        self.state.countdown = val
        self.state.save_settings()

    def _set_drive_consent(self, on: bool) -> None:
        self.state.drive_consent = on
        if not on and self.state.mode == "drive":
            self.state.set_mode("background")
        self.state.save_settings()
        self.state.changed.emit()

    def _set_capture(self, mode: str) -> None:
        self.state.capture_mode = mode
        self.state.save_settings()

        self.state.changed.emit()
        self.state.reconnect()

    def _set_remember(self, on: bool) -> None:
        self.state.remember_memory = on
        self.state.save_settings()

    def _refresh(self) -> None:
        self._mode_seg.set_mode(self.state.mode, self.state.drive_consent)
        p = provider_named(self.state.provider)
        has_ep = not p.scripted and bool(p.default_base_url)
        self._custom_url_row.setVisible(has_ep)
        if has_ep:
            expected = self.state.base_url_for(p.name)
            if self._custom_url_edit.text() != expected:
                self._custom_url_edit.setText(expected)
        if self._model_combo.currentText() != self.state.model:
            self._model_combo.blockSignals(True)
            self._model_combo.setCurrentText(self.state.model)
            self._model_combo.blockSignals(False)
