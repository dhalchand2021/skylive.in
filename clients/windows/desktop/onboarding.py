"""First-run setup for the Windows companion."""

import pywintypes
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QGraphicsDropShadowEffect,
    QLabel,
    QLineEdit,
    QPushButton,
)

from freefall.config import DEFAULT_KEY_ENVS
from .companion import avatar, exclude_window
from .settings import MODELS, preferences, store_key

_STEPS = (
    (
        "Welcome to Freefall",
        "Tell Freefall what you want to do. The floating companion can point things out, guide you through a task, or help you take action.",
    ),
    (
        "Choose how to work",
        "Dry-run previews your task. Guide points out the steps. Background works in one app. Drive controls your mouse and keyboard.",
    ),
    (
        "Use your voice",
        "Type a request or press Ctrl+Space to dictate. Choose your transcription provider in Settings.",
    ),
    (
        "Pick a model",
        "Any provider works. Your key is saved in Windows Credential Manager and used by Freefall on this PC.",
    ),
    (
        "What your model sees",
        "A task can share your instructions and screen with the services you choose. Check the recipients before starting and keep sensitive content out of view.",
    ),
    (
        "You’re ready",
        "Click the floating companion to open Freefall. Type a task and choose how you want to work. You can revisit these choices in Settings.",
    ),
)

_NAMES = {
    "fake": "Demo",
    "ollama": "Ollama",
    "lmstudio": "LM Studio",
    "chatgpt": "ChatGPT",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Gemini",
    "openrouter": "OpenRouter",
    "openai-compatible": "Compatible",
}


class _ProviderBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(self.palette().text().color(), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        chevrons = QPainterPath()
        for dy in (-1, 1):
            chevrons.moveTo(104, 12 + 1.8 * dy)
            chevrons.lineTo(107, 12 + 4.6 * dy)
            chevrons.lineTo(110, 12 + 1.8 * dy)
        painter.drawPath(chevrons)
        painter.end()


class Onboarding(QDialog):
    """Stage all changes until Finish. Only the caller can start a session."""

    def __init__(self, parent=None, step=4):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowTitle("Set up Freefall")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(540, 502)
        self.dark = getattr(parent, "dark", False)
        self.run_demo = False
        self.prefs = preferences()
        self._style()

        for x, text, action in (
            (9, "Close", self.reject),
            (32, "Minimize", self.showMinimized),
            (55, "Back", self._back),
        ):
            dot = QPushButton(self)
            dot.setAutoDefault(False)
            dot.setGeometry(x, 9, 14, 14)
            dot.setObjectName("dot")
            dot.setAccessibleName(text)
            dot.setToolTip(text)
            dot.clicked.connect(action)
        QShortcut("Alt+Left", self, activated=self._back)
        self.progress = []
        for i, (title, _) in enumerate(_STEPS, 1):
            bar = QPushButton(self)
            bar.setAutoDefault(False)
            bar.setObjectName("bar")
            bar.setGeometry(12 + 20 * i, 176, 16, 18)
            bar.setToolTip(title)
            bar.setAccessibleName(title)
            bar.clicked.connect(lambda checked=False, n=i: self._show_step(n))
            self.progress.append(bar)
        self.counter = self._label("muted", 158, 175, 320, 20)
        self.title = self._label("title", 32, 204, 476, 34)
        self.body = self._label("body", 32, 244, 476, 43)
        self.body.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.body.setWordWrap(True)
        self.speak = QCheckBox("Speak replies", self)
        self.hotkey = QCheckBox("Hold Ctrl + Alt + Space to dictate", self)
        for y, field, box in ((291, "speak", self.speak), (318, "hotkey", self.hotkey)):
            box.setChecked(self.prefs.value(field, False, type=bool))
            box.setGeometry(32, y, 476, 22)

        self.provider = _ProviderBox(self)
        self.provider.setGeometry(37, 288, 121, 24)
        self.provider.setAccessibleName("Provider")
        self.model = QLineEdit(self)
        self.model.setGeometry(169, 288, 339, 24)
        self.model.setAccessibleName("Model")
        self.key = QLineEdit(self)
        self.key.setGeometry(32, 319, 476, 25)
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setAccessibleName("API key")
        self.key.setPlaceholderText("API key · leave blank to use an existing key")
        self.hint = self._label("muted", 32, 319, 476, 16)

        self.models = {spec.partition(":")[0]: spec.partition(":")[2] for spec in MODELS}
        vendor, _, model = self.prefs.value("provider", MODELS[0]).partition(":")
        self.models[vendor] = model
        for name in self.models:
            self.provider.addItem(_NAMES.get(name, name), name)
        self.provider.setCurrentIndex(self.provider.findData(vendor))
        self.provider.currentIndexChanged.connect(self._provider_changed)
        self.model.textEdited.connect(self._model_changed)

        self.primary = QPushButton(self)
        self.primary.setObjectName("continue")
        self.primary.setDefault(True)
        self.primary.clicked.connect(self._next)
        shadow = QGraphicsDropShadowEffect(self.primary)
        shadow.setBlurRadius(11)
        shadow.setOffset(0, 2)
        shadow.setColor(QColor(255, 97, 45, 95))
        self.primary.setGraphicsEffect(shadow)
        self.demo = QPushButton("Run demo", self)
        self.demo.setAutoDefault(False)
        self.demo.setGeometry(130, 346, 88, 28)
        self.demo.clicked.connect(self._start_demo)
        self.model.setText(model)
        self._show_step(step)
        exclude_window(self)

    def _label(self, name, *rect):
        label = QLabel(self)
        label.setObjectName(name)
        label.setTextFormat(Qt.PlainText)
        label.setGeometry(*rect)
        return label

    def _style(self):
        bg, text, body, muted, field, border = (
            ("#191b22", "#f8f8fa", "#c3c7d1", "#a5aabb", "#31343e", "#3a3d47")
            if self.dark
            else ("#ffffff", "#15171c", "#575d6b", "#8b919d", "#ececec", "#f1f1f1")
        )
        self.surface = QColor(bg)
        self.setStyleSheet(f"""
            QWidget {{ background: transparent; color: {text}; font: 13px 'Segoe UI';
                border: none; padding: 0; margin: 0; min-height: 0; min-width: 0; }}
            QLabel#title {{ font-weight: 700; font-size: 26px; letter-spacing: -0.9px; }}
            QLabel#body {{ color: {body}; }}
            QLabel#muted {{ color: {muted}; font-size: 11px; font-weight: 600; }}
            QComboBox {{ padding-left: 12px; background: {field}; border-radius: 6px; }}
            QComboBox::drop-down {{ width: 19px; border: none; }}
            QComboBox::down-arrow {{ image: none; }}
            QComboBox QAbstractItemView {{ background: {bg}; color: {text}; selection-background-color: #ff6637; }}
            QLineEdit {{ padding: 0 5px; border: 1px solid {border}; border-radius: 6px; font: 12px Consolas; }}
            QLineEdit:focus, QComboBox:focus {{ border: 1px solid #ff8054; }}
            QPushButton {{ border-radius: 7px; font-weight: 600; }}
            QPushButton:hover, QPushButton:focus {{ background: {field}; }}
            QPushButton#dot {{ background: rgba(22, 55, 94, 55); border: 1px solid rgba(22, 55, 94, 25); }}
            QPushButton#dot:hover, QPushButton#dot:focus {{ background: #ff6637; }}
            QPushButton#continue {{ color: white; font-weight: 700;
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #ff9061, stop:1 #ff6231); }}
            QPushButton#continue:hover {{ background: #ff6837; }}
            QPushButton#continue:pressed {{ background: #eb5022; }}
        """)

    def _show_step(self, step):
        self.step = step
        self.counter.setText(f"Step {step} of {len(_STEPS)}")
        for i, bar in enumerate(self.progress, 1):
            bar.setEnabled(i < step)
        self.update()
        title, body = _STEPS[step - 1]
        self.title.setText(title)
        self.body.setText(body)
        for box in (self.speak, self.hotkey):
            box.setVisible(step == 3)
        for field in (self.provider, self.model, self.hint):
            field.setVisible(step == 4)
        self.key.hide()
        self.demo.setVisible(step == 6 and self.provider.currentData() == "fake")
        self.primary.setText("Finish" if step == 6 else "Continue")
        self.primary.setGeometry(32, 346, 80, 28)
        if step == 4:
            self._model_fields()
        elif step == 5 and self.provider.currentData() == "fake":
            self.body.setText(
                "The demo uses a scripted example. It won’t capture your screen, send a request to a model, or control your computer."
            )
        self.primary.setFocus()

    def _model_changed(self, value):
        self.models[self.provider.currentData()] = value

    def _provider_changed(self):
        self.key.clear()
        self.model.setText(self.models[self.provider.currentData()])
        self._model_fields()

    def _model_fields(self):
        vendor = self.provider.currentData()
        keyed = vendor in DEFAULT_KEY_ENVS
        self.key.setVisible(keyed)
        self.model.setReadOnly(vendor == "fake")
        self.model.setPlaceholderText("Default" if vendor == "chatgpt" else "Model name")
        self.hint.move(32, 350 if keyed else 319)
        self.hint.setText(
            {
                "fake": "A scripted model for a first look: no key, no network",
                "chatgpt": "Uses your signed-in Codex CLI",
                "ollama": "Start Ollama and choose an installed model",
                "lmstudio": "Start the local server in LM Studio",
            }.get(vendor, "You can also set up keys in Settings.")
        )
        self.primary.move(32, self.hint.y() + 27)

    def _back(self):
        if self.step > 1:
            self._show_step(self.step - 1)

    def _start_demo(self):
        self.run_demo = True
        self._next()

    def _next(self):
        vendor = self.provider.currentData()
        model = self.model.text().strip()
        if self.step in (4, 6) and not model and vendor != "chatgpt":
            self._show_step(4)
            self.hint.setText("Enter a model name to continue.")
            self.model.setFocus()
            return
        if self.step < len(_STEPS):
            self._show_step(self.step + 1)
            return
        if vendor in DEFAULT_KEY_ENVS and self.key.text().strip():
            try:
                store_key(vendor, self.key.text())
            except (ValueError, pywintypes.error):
                self._show_step(4)
                self.hint.setText("Couldn’t save the key in Windows Credential Manager. Try again.")
                self.key.setFocus()
                return
        self.prefs.setValue("provider", f"{vendor}:{model}")
        self.prefs.setValue("speak", self.speak.isChecked())
        self.prefs.setValue("hotkey", self.hotkey.isChecked())
        self.accept()

    def done(self, result):
        self.key.clear()
        super().done(result)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() < 160:
            self.windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        frame = QPainterPath()
        frame.addRoundedRect(QRectF(self.rect()), 16, 16)
        painter.setClipPath(frame)
        painter.fillRect(self.rect(), self.surface)
        gradient = QLinearGradient(0, 0, 0, 160)
        colors = (
            ("#121a33", "#1e2747", "#3b2e4a", "#5a3542") if self.dark else ("#90b4ec", "#cbd3e8", "#f6cca8", "#f4a079")
        )
        for offset, color in zip((0, 0.34, 0.66, 1), colors):
            gradient.setColorAt(offset, QColor(color))
        painter.fillRect(0, 0, 540, 160, gradient)
        font = QFont("Segoe UI", weight=QFont.DemiBold)
        font.setPixelSize(12)
        painter.setFont(font)
        for name, x, y, width in (
            ("Local", 270, 24, 56),
            ("OpenRouter", 120, 56, 95),
            ("Anthropic", 325, 56, 82),
            ("OpenAI", 215, 94, 68),
            ("Gemini", 420, 94, 65),
        ):
            rect = QRectF(x - width / 2, y - 14, width, 28)
            painter.setBrush(QColor(255, 255, 255, 35 if self.dark else 170))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 14, 14)
            painter.setPen(QColor("white" if self.dark else "#3c3c3c"))
            painter.drawText(rect, Qt.AlignCenter, name)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(245, 105, 50, 50, avatar())
        painter.setPen(Qt.NoPen)
        for i, bar in enumerate(self.progress, 1):
            color = "#50525b" if self.dark else "#dbdbdb"
            if i <= self.step:
                color = "#ff5e30" if i == self.step else "#ffb39d"
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(bar.x(), 183.5, 16, 3), 1.5, 1.5)
        painter.end()
