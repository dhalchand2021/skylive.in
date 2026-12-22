"""Windows preferences. Only non-secret preferences go into QSettings."""

import os
from dataclasses import fields

import win32cred
import pywintypes
from PySide6.QtCore import QSettings, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QScrollArea,
    QPushButton,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from freefall.app_notes import AppNotes
from freefall.config import Config, DEFAULT_KEY_ENVS, load_config
from .companion import exclude_window

MODELS = [
    "fake:demo",
    "ollama:gemma3",
    "lmstudio:local-model",
    "chatgpt:",
    "openai:gpt-4.1",
    "anthropic:claude-sonnet-4-5",
    "gemini:gemini-2.5-flash",
    "openrouter:anthropic/claude-haiku-5.5",
    "openai-compatible:local-model",
]


def preferences():
    return QSettings("Freefall", "Windows")


def editable(items, value):
    box = QComboBox()
    box.setEditable(True)
    box.addItems(items)
    box.setCurrentText(value)
    box.setInsertPolicy(QComboBox.NoInsert)
    return box


def credential_name(vendor):
    return "Freefall/Desktop/" + vendor


def store_key(vendor: str, value: str):
    if vendor not in DEFAULT_KEY_ENVS:
        raise ValueError("Select a supported API key provider.")
    if not value.strip():
        raise ValueError("Enter an API key.")
    win32cred.CredWrite(
        dict(
            Type=win32cred.CRED_TYPE_GENERIC,
            TargetName=credential_name(vendor),
            UserName=vendor,
            CredentialBlob=value.strip().encode(),
            Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE,
        ),
        0,
    )


def read_key(vendor):
    try:
        saved = win32cred.CredRead(credential_name(vendor), win32cred.CRED_TYPE_GENERIC)
        return saved["CredentialBlob"].decode("utf-8")
    except pywintypes.error as exc:
        if exc.winerror != 1168:
            raise
    return ""


class DesktopConfig(Config):
    def api_key(self, vendor):
        if vendor in DEFAULT_KEY_ENVS:
            stored = read_key(vendor)
            if stored:
                return stored
        return super().api_key(vendor)


def use_keys(cfg):
    return DesktopConfig(**{f.name: getattr(cfg, f.name) for f in fields(cfg) if f.init})


def _style(dark):
    """Use Freefall's surface, sunken, ink and accent colors in this dialog only."""
    base, panel, ink, muted, border = (
        ("#1d1f26", "#15171c", "#f3f4f7", "#a4a9b5", "#34363d")
        if dark
        else ("#ffffff", "#f2f3f5", "#15171c", "#5a606c", "#dedfe2")
    )
    accent, selection, high, deep = (
        ("#ff7246", "#44261f", "#ff9c73", "#f0582b") if dark else ("#ff6233", "#ffe7df", "#ff8f61", "#e34a1c")
    )
    return f"""
        QWidget {{ font: 13px "Segoe UI"; color: {ink}; selection-background-color: {accent};
                   selection-color: white; }}
        QDialog {{ background: {base}; }}
        QFrame#rail {{ background: {panel}; border-right: 1px solid {border}; }}
        QListWidget {{ background: transparent; border: none; outline: none; }}
        QListWidget::item {{ height: 34px; border-radius: 7px; padding-left: 8px; }}
        QListWidget::item:hover {{ background: {border}; }}
        QListWidget::item:selected {{ background: {selection}; color: {ink}; }}
        QListWidget::item:focus {{ border: 1px solid {accent}; }}
        QLabel#title {{ font-size: 15px; font-weight: 600; }}
        QLabel#section {{ font-size: 12px; font-weight: 600; }}
        QLabel#muted {{ font-size: 12px; color: {muted}; }}
        QFrame#group {{ background: {panel}; border: 1px solid {border}; border-radius: 10px; }}
        QComboBox, QLineEdit, QPlainTextEdit {{
            background: {base}; border: 1px solid {border}; border-radius: 8px;
            padding: 5px 8px; placeholder-text-color: {muted};
        }}
        QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{ border-color: {accent}; }}
        QComboBox QLineEdit {{ background: transparent; border: none; padding: 0; }}
        QComboBox QAbstractItemView {{ background: {base}; border: 1px solid {border}; }}
        QComboBox::drop-down {{ border: none; width: 23px; }}
        QPushButton {{ border: 1px solid {border}; border-radius: 7px; background: {base};
                      min-width: 60px; padding: 5px 12px; }}
        QPushButton:hover, QPushButton:focus {{ border-color: {accent}; }}
        QPushButton:pressed {{ background: {selection}; }}
        QPushButton#save {{ color: white; font-weight: 600; border-color: {accent};
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {high}, stop:1 {accent}); }}
        QPushButton#save:hover, QPushButton#save:focus {{ background: {accent}; border-color: {deep}; }}
        QPushButton#save:pressed {{ background: {deep}; }}
    """


def _icon(glyph, color):
    pixmap = QPixmap(40, 40)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(0, 0, 20, 20, 5, 5)
        painter.setPen(Qt.white)
        font = QFont("Segoe MDL2 Assets")
        font.setPixelSize(12)
        painter.setFont(font)
        painter.drawText(0, 0, 20, 20, Qt.AlignCenter, glyph)
    icon = QIcon(pixmap)
    icon.addPixmap(pixmap, QIcon.Selected)
    return icon


class _Switch(QCheckBox):
    """Keep native checkbox semantics while matching the settings switches."""

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 52, 28)

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(self.palette().windowText().color())
            painter.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, self.text())
            x, y = self.width() - 35, (self.height() - 18) // 2
            accent = self.palette().highlight().color()
            if self.hasFocus():
                painter.setPen(accent)
                painter.drawRoundedRect(x - 2, y - 2, 36, 22, 11, 11)
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent if self.isChecked() else QColor("#8c919c"))
            painter.drawRoundedRect(x, y, 32, 18, 9, 9)
            painter.setBrush(Qt.white)
            painter.drawEllipse(x + (16 if self.isChecked() else 2), y + 2, 14, 14)


class Settings(QDialog):
    def __init__(self, parent, target, *, dark=None):
        super().__init__(parent)
        if dark is None:
            dark = getattr(parent, "dark", QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark)
        self.setStyleSheet(_style(dark))
        self.setWindowTitle("Freefall settings")
        self.resize(700, 520)
        self.prefs = preferences()
        main = QHBoxLayout(self)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(170)
        nav = QVBoxLayout(rail)
        nav.setContentsMargins(10, 14, 10, 10)
        nav.setSpacing(14)
        brand = QLabel("Freefall")
        brand.setObjectName("title")
        brand.setIndent(8)
        nav.addWidget(brand)
        self.sidebar = QListWidget()
        self.sidebar.setIconSize(QSize(20, 20))
        self.sidebar.setSpacing(2)
        nav.addWidget(self.sidebar)
        main.addWidget(rail)
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 14, 20, 16)
        main.addLayout(layout)
        self.tabs = QStackedWidget()
        layout.addWidget(self.tabs)
        self.sidebar.currentRowChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self.sidebar.setCurrentRow)
        models_page = self.page("Models", "\ue950", "#7eafff" if dark else "#5e9bff")
        models = self.group(models_page, "Brain")
        self.model = editable(MODELS, self.prefs.value("provider", MODELS[0]))
        self.decider = editable(
            ["local", "structured:openai:gpt-4.1-mini", "openai:gpt-6-luna"], self.prefs.value("decider", "local")
        )
        models.addRow("Planner", self.model)
        models.addRow("Safety check", self.decider)
        self.hint(
            models,
            "Enter any supported vendor:model. Demo previews a scripted task on a simulated display. "
            "ChatGPT uses your signed-in Codex CLI.",
        )
        keys = self.group(models_page, "API keys")
        self.vendor = QComboBox()
        self.vendor.addItems(sorted(DEFAULT_KEY_ENVS))
        self.vendor.setCurrentText(
            self.model.currentText().partition(":")[0]
            if self.model.currentText().partition(":")[0] in DEFAULT_KEY_ENVS
            else "openai"
        )
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        keys.addRow("Key for", self.vendor)
        keys.addRow("API key", self.secret)
        row = QHBoxLayout()
        row.addStretch()
        for label, remove in [("Store key", False), ("Remove key", True)]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, remove=remove: self.manage_key(remove))
            row.addWidget(button)
        keys.addRow(row)
        self.hint(keys, "Key changes apply immediately in Windows Credential Manager. Environment keys also work.")
        self.vendor.currentTextChanged.connect(self.key_status)
        self.model.currentTextChanged.connect(self.match_vendor)
        self.key_status()
        voice_page = self.page("Voice", "\ue720", "#ff7246" if dark else "#ff6233")
        voice = self.group(voice_page, "Dictation")
        self.stt = editable(
            [
                "whisper-local",
                "parakeet:v3",
                "openai:gpt-4o-mini-transcribe",
                "gemini:gemini-2.5-flash",
                "deepseek:asr",
            ],
            self.prefs.value("stt", "whisper-local"),
        )
        self.language = QLineEdit(self.prefs.value("language", ""))
        self.language.setPlaceholderText("Auto • en, hi, fr…")
        self.speak = _Switch("Speak replies")
        self.speak.setChecked(self.prefs.value("speak", False, type=bool))
        self.hotkey = _Switch("Hold Ctrl + Alt + Space to dictate")
        self.hotkey.setChecked(self.prefs.value("hotkey", False, type=bool))
        self.live = editable(
            ["gemini-live:gemini-live-1", "openai-realtime:gpt-realtime"],
            self.prefs.value("live", "gemini-live:gemini-live-1"),
        )
        voice.addRow("Transcription", self.stt)
        voice.addRow("Language", self.language)
        voice.addRow(self.hotkey)
        self.hint(
            voice,
            "Dictation fills the task box for review. Whisper local requires a local server on port 8178.",
        )
        live = self.group(voice_page, "Live voice and replies")
        live.addRow("Live model", self.live)
        live.addRow(self.speak)
        self.hint(live, "Live streams audio until you stop it. On-device transcription keeps Live voice off.")
        notes_page = self.page("App notes", "\ue70f", "#ffbb2e" if dark else "#f2a600")
        personal = self.group(notes_page, "Instructions for one app")
        self.notes_app = QLineEdit(target)
        self.notes_app.setPlaceholderText("Executable name, e.g. notepad")
        personal.addRow("App", self.notes_app)
        self.notes = QPlainTextEdit()
        self.notes.setReadOnly(True)
        self.notes.setPlaceholderText("No notes for this app")
        personal.addRow(self.notes)
        self.note = QLineEdit()
        self.note.setPlaceholderText("Add an instruction for this app")
        personal.addRow(self.note)
        actions = QHBoxLayout()
        actions.addStretch()
        for text, fn in [("Add note", self.add_note), ("Remove app notes", self.remove_notes)]:
            button = QPushButton(text)
            button.clicked.connect(fn)
            actions.addWidget(button)
        personal.addRow(actions)
        self.hint(personal, "Notes are saved immediately on this PC and shared with the selected planner for that app.")
        self.store = AppNotes.in_data_dir(load_config().data_dir)
        self.notes_app.textChanged.connect(self.refresh_notes)
        self.refresh_notes()
        memory_page = self.page("Memory", "\ue8f1", "#38c98b" if dark else "#1fa971")
        memory = self.group(memory_page, "Planner preferences")
        self.memory = QPlainTextEdit()
        self.memory.setMinimumHeight(220)
        self.memory.setPlainText(self.prefs.value("memory", ""))
        self.memory.setPlaceholderText("Preferences for the planner, e.g. use keyboard shortcuts")
        memory.addRow(self.memory)
        self.hint(memory, "Saved on this PC and shared with the planner for every real task. Clear to forget.")
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setObjectName("save")
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.sidebar.setCurrentRow(0)
        exclude_window(self)

    def page(self, title, glyph, color):
        QListWidgetItem(_icon(glyph, color), title, self.sidebar)
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("title")
        column.addWidget(heading)
        column.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background:transparent}")
        scroll.setWidget(page)
        self.tabs.addWidget(scroll)
        return column

    def group(self, column, title):
        heading = QLabel(title)
        heading.setObjectName("section")
        column.insertWidget(column.count() - 1, heading)
        panel = QFrame()
        panel.setObjectName("group")
        column.insertWidget(column.count() - 1, panel)
        form = QFormLayout(panel)
        form.setContentsMargins(12, 12, 12, 12)
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        return form

    def hint(self, layout, text):
        label = QLabel(text)
        label.setWordWrap(True)
        label.setObjectName("muted")
        layout.addRow(label)

    def refresh_notes(self):
        try:
            result = self.store.for_app(self.notes_app.text().strip())
            self.notes.setPlainText("\n".join(result[1]) if result else "")
        except (OSError, ValueError) as exc:
            self.notes.setPlainText(str(exc))

    def add_note(self):
        try:
            self.store.add(self.notes_app.text().strip(), self.note.text().strip())
            self.note.clear()
            self.refresh_notes()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "App notes", str(exc))

    def remove_notes(self):
        name = self.notes_app.text().strip()
        if (
            name
            and QMessageBox.question(self, "App notes", f"Remove all notes for {name}?", defaultButton=QMessageBox.No)
            == QMessageBox.Yes
        ):
            try:
                self.store.remove(name)
                self.refresh_notes()
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "App notes", str(exc))

    def match_vendor(self, model):
        vendor = model.partition(":")[0].strip().lower()
        if vendor in DEFAULT_KEY_ENVS and not self.secret.text():
            self.vendor.setCurrentText(vendor)

    def key_status(self):
        vendor = self.vendor.currentText()
        self.secret.clear()
        if read_key(vendor):
            hint = "Stored • enter a replacement"
        elif any(os.environ.get(name) for name in DEFAULT_KEY_ENVS[vendor]):
            hint = "Using environment key"
        else:
            hint = "Paste a key"
        self.secret.setPlaceholderText(hint)

    def manage_key(self, remove):
        vendor = self.vendor.currentText()
        name = credential_name(vendor)
        try:
            if remove:
                if (
                    read_key(vendor)
                    and QMessageBox.question(
                        self, "Remove key", f"Remove the stored {vendor} API key?", defaultButton=QMessageBox.No
                    )
                    == QMessageBox.Yes
                ):
                    win32cred.CredDelete(name, win32cred.CRED_TYPE_GENERIC)
            elif self.secret.text().strip():
                store_key(vendor, self.secret.text())
            self.key_status()
        except pywintypes.error as exc:
            QMessageBox.warning(self, "Credential Manager", str(exc))

    def save(self):
        if self.secret.text():
            self.sidebar.setCurrentRow(0)
            self.secret.setFocus()
            QMessageBox.information(self, "API key", "Use Store key or clear the key field before saving.")
            return
        if len(self.memory.toPlainText()) > 4000:
            self.sidebar.setCurrentRow(3)
            self.memory.setFocus()
            QMessageBox.warning(self, "Memory", "Keep preferences under 4,001 characters.")
            return
        self.prefs.setValue("memory", self.memory.toPlainText().strip())
        for key, box in [("provider", self.model), ("decider", self.decider), ("stt", self.stt), ("live", self.live)]:
            self.prefs.setValue(key, box.currentText().strip())
        self.prefs.setValue("language", self.language.text().strip())
        self.prefs.setValue("speak", self.speak.isChecked())
        self.prefs.setValue("hotkey", self.hotkey.isChecked())
        self.accept()
