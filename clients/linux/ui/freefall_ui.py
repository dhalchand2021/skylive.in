#!/usr/bin/env python3
"""Freefall — a small GTK3 front-end for the Linux client.

The Linux client (Rust, in clients/linux) is headless: it takes one task with
--text and exits. This window wraps it with a text box, a push-to-talk button
(arecord + DeepSeek ASR), mode/app selectors and a model list that writes the
brain's provider into ~/.config/freefall/config.toml.

Run it with the Linux client installed in PATH (or set FREEFALL_BIN to the
AppImage / freefall-linux binary). It needs python3-gi (GTK 3), arecord for
the microphone, and wmctrl (optional) to list open apps.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

HOME = Path.home()
CONFIG_DIR = HOME / ".config" / "freefall"
CONFIG_TOML = CONFIG_DIR / "config.toml"
UI_JSON = CONFIG_DIR / "ui.json"
CONSENT = HOME / ".freefall" / "client-consent.json"

DEFAULT_MODEL = "deepseek:deepseek-flash"
DEFAULT_DEEPSEEK_URL = "https://api.deepseek.com"

# vendor, label, suggested models, self-hosted (URL base field applies)
VENDOR_INFO: list[tuple[str, str, list[str], bool]] = [
    ("deepseek", "DeepSeek", ["deepseek-flash", "deepseek-v4-pro"], False),
    ("openai", "OpenAI", ["gpt-6-luna"], False),
    ("anthropic", "Anthropic", ["claude-haiku-5-5", "claude-sonnet-5"], False),
    ("gemini", "Google Gemini", ["gemini-3.1-flash-lite"], False),
    ("openrouter", "OpenRouter", ["anthropic/claude-haiku-5.5", "google/gemini-3.1-flash-lite"], False),
    ("ollama", "Ollama (local)", ["qwen3-vl:4b-instruct"], True),
    ("lmstudio", "LM Studio (local)", [], True),
    ("vllm", "vLLM (local)", [], True),
    ("openai-compatible", "OpenAI-compatible (local or remote)", [], True),
    ("fake", "Offline demo (fake:demo)", ["demo"], False),
]

KEY_ENVS = {
    "deepseek": "DEEPSEEK_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "vercel": "AI_GATEWAY_API_KEY",
    "openai-compatible": "OPENAI_COMPATIBLE_API_KEY",
}

BASE_URL_DEFAULTS = {
    "ollama": "http://localhost:11434/v1",
    "lmstudio": "http://localhost:1234/v1",
    "vllm": "http://localhost:8000/v1",
    "openai-compatible": "http://localhost:8000/v1",
}

KNOWN_LABELS = {
    "deepseek:deepseek-flash": "DeepSeek V4.1 Flash",
    "deepseek:deepseek-v4-pro": "DeepSeek V4 Pro (no vision)",
    "openai:gpt-6-luna": "OpenAI GPT-6 Luna",
    "anthropic:claude-haiku-5-5": "Claude Haiku 5.5",
    "anthropic:claude-sonnet-5": "Claude Sonnet 5",
    "gemini:gemini-3.1-flash-lite": "Gemini 3.1 Flash Lite",
    "openrouter:anthropic/claude-haiku-5.5": "Claude Haiku 5.5 (OpenRouter)",
    "openrouter:google/gemini-3.1-flash-lite": "Gemini 3.1 Flash Lite (OpenRouter)",
    "ollama:qwen3-vl:4b-instruct": "Qwen3-VL 4B (Ollama local)",
    "fake:demo": "Offline demo",
}

SEED_MODELS = [
    spec
    for spec in KNOWN_LABELS
    if spec not in ("anthropic:claude-sonnet-5", "openrouter:google/gemini-3.1-flash-lite")
]

DECIDERS = [
    ("local", "Local (offline, recommended)"),
    ("structured:deepseek:deepseek-flash", "DeepSeek (structured)"),
    ("openai:gpt-6-luna", "OpenAI Decisions (gpt-6-luna)"),
    ("gemini-decision:gemini-decision-2", "Google Gemini Decisions"),
]

# vendor -> the company the client's consent step names (clients/core/src/disclosure.rs)
COMPANY = {
    "openrouter": "OpenRouter",
    "openai": "OpenAI",
    "openai-responses": "OpenAI",
    "openai-decisions": "OpenAI",
    "openai-realtime": "OpenAI",
    "anthropic": "Anthropic",
    "claude": "Anthropic",
    "gemini": "Google",
    "google": "Google",
    "gemini-live": "Google",
    "gemini-computer-use": "Google",
    "gemini-decision": "Google",
    "deepseek": "DeepSeek",
    "vercel": "Vercel",
}
ROUTED_COMPANY = {
    "google": "Google",
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "meta-llama": "Meta",
    "mistralai": "Mistral",
    "qwen": "Alibaba Cloud",
    "x-ai": "xAI",
    "deepseek": "DeepSeek",
    "moonshotai": "Moonshot AI",
    "z-ai": "Zhipu AI",
}
SELF_HOSTED = {"ollama": "Ollama", "lmstudio": "LM Studio", "vllm": "vLLM", "openai-compatible": "OpenAI-compatible"}
OFFLINE = {"local", "heuristic", "none", "fake", "off", "whisper-local", "parakeet", "canary", "whisper"}

MODES = [
    ("dry-run", "Try"),
    ("guide", "Guide"),
    ("background", "Act on an app"),
]

MODE_HELP = {
    "dry-run": (
        "Try: Freefall looks at the screen and shows what it would do without clicking or typing. "
        "Do not move the mouse or type while it works (it stops)."
    ),
    "guide": (
        "Guide: explains what it would do and where, but never acts. "
        "Do not move the mouse or type while it works (it stops)."
    ),
    "background": (
        "Act on an app (Background): works inside the chosen app; you can keep using the mouse and "
        "keyboard in other apps. Esc twice stops it."
    ),
}

CSS = b"""
#title { font-size: 18px; font-weight: bold; }
#subtitle { font-size: 10px; }
#mic-button { font-weight: bold; padding: 8px 14px; }
#send-button { font-weight: bold; padding: 8px 18px; }
#stop-button { padding: 4px 10px; }
#output { font-family: monospace; font-size: 10pt; }
#status { font-weight: bold; }
#hint { font-size: 9px; }
#mode-help { font-size: 9px; }
"""


# ------------------------------------------------------------------- config
def freefall_bin() -> str:
    """The Linux client to run: FREEFALL_BIN, ~/.local/bin/freefall, or PATH."""
    env = os.environ.get("FREEFALL_BIN", "").strip()
    if env:
        return env
    installed = HOME / ".local" / "bin" / "freefall"
    if installed.is_file() and os.access(installed, os.X_OK):
        return str(installed)
    return shutil.which("freefall") or "freefall"


def read_config() -> dict:
    try:
        with open(CONFIG_TOML, "rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def _toml_value(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise TypeError(type(v))


def _dump_toml(data: dict) -> str:
    lines = []
    scalars = {k: v for k, v in data.items() if not isinstance(v, dict)}
    tables = {k: v for k, v in data.items() if isinstance(v, dict)}
    for k, v in scalars.items():
        lines.append(f"{k} = {_toml_value(v)}")
    for name, table in tables.items():
        lines.append("")
        lines.append(f"[{name}]")
        for k, v in table.items():
            if isinstance(v, dict):
                continue
            try:
                lines.append(f"{k} = {_toml_value(v)}")
            except TypeError:
                pass
    return "\n".join(lines) + "\n"


def save_config(provider: str | None = None, decider: str | None = None, base_urls: dict | None = None) -> None:
    data = read_config()
    if provider is not None:
        data["provider"] = provider
    if decider is not None:
        data["decider"] = decider
    if base_urls:
        merged = dict(data.get("base_urls") or {})
        merged.update(base_urls)
        data["base_urls"] = merged
    text = _dump_toml(data)
    tomllib.loads(text)  # never write a config the brain cannot parse
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if CONFIG_TOML.exists():
        try:
            Path(str(CONFIG_TOML) + ".bak").write_bytes(CONFIG_TOML.read_bytes())
        except OSError:
            pass
    CONFIG_TOML.write_text(text)
    try:
        os.chmod(CONFIG_TOML, 0o600)
    except OSError:
        pass


def label_for(spec: str) -> str:
    return KNOWN_LABELS.get(spec) or spec


def load_ui_state() -> dict:
    current = str(read_config().get("provider") or DEFAULT_MODEL)
    state: dict = {"current": current, "models": [], "base_urls": {}}
    loaded = False
    try:
        data = json.loads(UI_JSON.read_text())
        if isinstance(data, dict):
            state["models"] = [m for m in (data.get("models") or []) if isinstance(m, dict) and m.get("spec")]
            state["base_urls"] = dict(data.get("base_urls") or {})
            if data.get("current"):
                state["current"] = str(data["current"])
            loaded = True
    except (OSError, ValueError):
        pass
    if not loaded and not state["models"]:
        for spec in SEED_MODELS:
            vendor, _, model = spec.partition(":")
            state["models"].append({"spec": spec, "vendor": vendor, "model": model, "label": label_for(spec)})
    if not any(m.get("spec") == state["current"] for m in state["models"]):
        vendor, _, model = state["current"].partition(":")
        state["models"].insert(
            0, {"spec": state["current"], "vendor": vendor, "model": model, "label": label_for(state["current"])}
        )
    return state


def save_ui_state(state: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = UI_JSON.with_suffix(".json.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, UI_JSON)


def current_model_entry(state: dict) -> dict:
    for m in state["models"]:
        if m.get("spec") == state.get("current"):
            return m
    spec = str(state.get("current", DEFAULT_MODEL))
    vendor, _, model = spec.partition(":")
    return {"spec": spec, "vendor": vendor, "model": model, "label": label_for(spec)}


# -------------------------------------------------------------------- consent
def _is_loopback(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").strip().lower()
    if host == "localhost":
        return True
    try:
        import ipaddress

        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _host(url: str) -> str:
    return urllib.parse.urlsplit(url).hostname or url


def recipient(spec: str, base_urls: dict) -> str | None:
    """The recipient name the client's consent step uses for one spec."""
    spec = (spec or "").strip()
    if not spec:
        return None
    vendor, _, rest = spec.partition(":")
    vendor = vendor.strip().lower()
    rest = rest.strip()
    if vendor in OFFLINE:
        return None
    if vendor == "structured":
        return recipient(rest, base_urls)
    if vendor in SELF_HOSTED:
        url = str(
            base_urls.get(vendor) or os.environ.get(f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL") or ""
        )
        if not url:
            return None if vendor != "openai-compatible" else "the OpenAI-compatible server set in the brain's config"
        if _is_loopback(url):
            return None
        return f"the {SELF_HOSTED[vendor]} server at {_host(url)}"
    company = COMPANY.get(vendor) or {
        "jev": "TypeSafe",
        "typesafe": "TypeSafe",
        "qwen": "Alibaba Cloud",
    }.get(vendor)
    if not company:
        return vendor
    if vendor == "openrouter" and "/" in rest:
        routed = ROUTED_COMPANY.get(rest.split("/", 1)[0].lower())
        if routed and routed != company:
            return f"{company} ({routed} model)"
    return company


def expected_recipients(provider: str, decider: str, stt: str, base_urls: dict) -> list[str]:
    out = []
    for spec in (provider, decider, stt):
        name = recipient(spec, base_urls)
        if name and name not in out:
            out.append(name)
    return out


def accepted_recipients() -> set[str]:
    try:
        data = json.loads(CONSENT.read_text())
        return set(data.get("accepted") or [])
    except (OSError, ValueError):
        return set()


def missing_recipients(provider: str, decider: str, stt: str, base_urls: dict) -> list[str]:
    return [r for r in expected_recipients(provider, decider, stt, base_urls) if r not in accepted_recipients()]


# ----------------------------------------------------------------------- ASR
def deepseek_base_url(base_urls: dict) -> str:
    env = os.environ.get("FREEFALL_DEEPSEEK_BASE_URL", "").strip()
    url = env or str(base_urls.get("deepseek") or DEFAULT_DEEPSEEK_URL)
    return url.rstrip("/")


def transcribe_wav(path: str, base_urls: dict) -> str:
    """Transcribe a 16 kHz mono WAV with DeepSeek's speech-to-text endpoint."""
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set (needed for speech-to-text)")
    wav = Path(path).read_bytes()
    boundary = "----freefall" + uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
        "Content-Type: audio/wav\r\n\r\n"
    ).encode()
    body = head + wav + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"{deepseek_base_url(base_urls)}/v1/tools/asr",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    return (data.get("text") or "").strip()


def running_apps() -> list[str]:
    names: set[str] = set()
    try:
        out = subprocess.run(["wmctrl", "-lx"], capture_output=True, text=True, timeout=2).stdout
        for line in out.splitlines():
            parts = line.split(None, 4)
            if len(parts) < 3:
                continue
            for n in parts[2].split(".", 1):
                n = n.strip().lower()
                if n and n not in ("freefall", "conky"):
                    names.add(n)
    except (OSError, subprocess.SubprocessError):
        pass
    return sorted(names)


def main() -> int:
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GdkPixbuf, GLib, Gtk
    except (ImportError, ValueError) as exc:
        print(f"freefall-ui needs PyGObject and GTK 3 (python3-gi, gir1.2-gtk-3.0): {exc}", file=sys.stderr)
        return 2

    icon_path = HOME / ".local" / "share" / "icons" / "hicolor" / "48x48" / "apps" / "freefall.png"

    class FreefallWindow(Gtk.Window):
        def __init__(self):
            super().__init__(title="Freefall")
            self.set_default_size(800, 620)
            self.set_size_request(640, 500)
            self.set_border_width(12)
            self.set_position(Gtk.WindowPosition.CENTER)
            self.set_wmclass("freefall", "Freefall")
            if icon_path.is_file():
                try:
                    self.set_icon_from_file(str(icon_path))
                except Exception:
                    pass
            self.connect("delete-event", self.on_close)

            self.state = load_ui_state()
            self.proc = None
            self.rec_proc = None
            self.rec_file = None
            self.busy = False
            self.recording = False
            self.transcribing = False
            self.stopping = False
            self.rec_timer = 0
            self._loading_mode = True

            self.build_ui()
            self._loading_mode = False
            self.refresh_model_label()
            self.on_mode_toggled(None)
            self.populate_apps()
            self.update_controls()

        # -------------------------------------------------------------- UI
        def build_ui(self):
            css = Gtk.CssProvider()
            css.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=9)
            self.add(root)

            header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
            if icon_path.is_file():
                try:
                    pix = GdkPixbuf.Pixbuf.new_from_file_at_size(str(icon_path), 40, 40)
                    header.pack_start(Gtk.Image.new_from_pixbuf(pix), False, False, 0)
                except Exception:
                    pass
            titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            title = Gtk.Label(label="Freefall")
            title.set_name("title")
            title.set_halign(Gtk.Align.START)
            self.subtitle = Gtk.Label(label="")
            self.subtitle.set_name("subtitle")
            self.subtitle.set_halign(Gtk.Align.START)
            self.subtitle.set_ellipsize(3)
            titles.pack_start(title, False, False, 0)
            titles.pack_start(self.subtitle, False, False, 0)
            header.pack_start(titles, True, True, 0)
            self.models_button = Gtk.Button(label="Models and keys…")
            self.models_button.set_tooltip_text("Add models, pick a saved one, set provider keys for this session")
            self.models_button.connect("clicked", self.open_models_dialog)
            header.pack_end(self.models_button, False, False, 0)
            root.pack_start(header, False, False, 0)

            mode_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
            self.mode_radios = {}
            prev = None
            for key, label in MODES:
                rb = Gtk.RadioButton.new_with_label_from_widget(prev, label)
                if prev is None:
                    rb.set_active(True)
                rb.connect("toggled", self.on_mode_toggled)
                self.mode_radios[key] = rb
                mode_box.pack_start(rb, False, False, 0)
                prev = rb
            root.pack_start(mode_box, False, False, 0)

            self.mode_help = Gtk.Label(label="")
            self.mode_help.set_name("mode-help")
            self.mode_help.set_line_wrap(True)
            self.mode_help.set_halign(Gtk.Align.START)
            root.pack_start(self.mode_help, False, False, 0)

            app_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            app_row.pack_start(Gtk.Label(label="App:"), False, False, 0)
            self.app_combo = Gtk.ComboBoxText.new_with_entry()
            self.app_combo.set_tooltip_text("App to act in (process name or WM_CLASS; e.g. chrome, firefox, gedit)")
            try:
                self.app_combo.get_child().set_placeholder_text("e.g. chrome")
                self.app_combo.get_child().set_text("chrome")
                self.app_combo.get_child().set_width_chars(16)
            except Exception:
                pass
            app_row.pack_start(self.app_combo, True, True, 0)
            self.app_refresh = Gtk.Button(label="↻")
            self.app_refresh.set_tooltip_text("Refresh the list of open apps")
            self.app_refresh.connect("clicked", lambda *_: self.populate_apps())
            app_row.pack_start(self.app_refresh, False, False, 0)
            app_row.pack_start(Gtk.Label(label="  Time limit:"), False, False, 0)
            self.timeout_spin = Gtk.SpinButton.new_with_range(30, 900, 30)
            self.timeout_spin.set_value(180)
            self.timeout_spin.set_tooltip_text("Maximum seconds per task (--seconds)")
            app_row.pack_start(self.timeout_spin, False, False, 0)
            app_row.pack_start(Gtk.Label(label="s"), False, False, 0)
            root.pack_start(app_row, False, False, 0)

            input_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.entry = Gtk.Entry()
            self.entry.set_placeholder_text("What should Freefall do?")
            self.entry.set_hexpand(True)
            self.entry.connect("activate", self.on_send)
            input_row.pack_start(self.entry, True, True, 0)

            self.mic_button = Gtk.Button()
            self.mic_button.set_name("mic-button")
            mic_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            self.mic_image = Gtk.Image.new_from_icon_name("audio-input-microphone", Gtk.IconSize.BUTTON)
            self.mic_label = Gtk.Label(label="Talk")
            mic_box.pack_start(self.mic_image, False, False, 0)
            mic_box.pack_start(self.mic_label, False, False, 0)
            self.mic_button.add(mic_box)
            self.mic_button.set_tooltip_text("Click to record, click again to stop and transcribe with DeepSeek")
            self.mic_button.connect("clicked", self.on_mic)
            input_row.pack_start(self.mic_button, False, False, 0)

            self.send_button = Gtk.Button(label="Send")
            self.send_button.set_name("send-button")
            self.send_button.set_image(Gtk.Image.new_from_icon_name("go-next", Gtk.IconSize.BUTTON))
            self.send_button.set_always_show_image(True)
            self.send_button.connect("clicked", self.on_send)
            input_row.pack_start(self.send_button, False, False, 0)
            root.pack_start(input_row, False, False, 0)

            frame = Gtk.Frame(label="Output")
            scroller = Gtk.ScrolledWindow()
            scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
            scroller.set_hexpand(True)
            scroller.set_vexpand(True)
            self.textview = Gtk.TextView()
            self.textview.set_name("output")
            self.textview.set_editable(False)
            self.textview.set_cursor_visible(False)
            self.textview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
            self.textview.set_left_margin(8)
            self.textview.set_right_margin(8)
            self.textview.set_top_margin(6)
            self.textview.set_bottom_margin(6)
            scroller.add(self.textview)
            frame.add(scroller)
            root.pack_start(frame, True, True, 0)

            status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            self.status_label = Gtk.Label(label="Ready")
            self.status_label.set_name("status")
            self.status_label.set_halign(Gtk.Align.START)
            self.status_label.set_ellipsize(3)
            status_row.pack_start(self.status_label, True, True, 0)
            self.clear_button = Gtk.Button(label="Clear")
            self.clear_button.connect("clicked", self.on_clear)
            status_row.pack_start(self.clear_button, False, False, 0)
            self.stop_button = Gtk.Button(label="Stop task")
            self.stop_button.set_name("stop-button")
            self.stop_button.set_sensitive(False)
            self.stop_button.connect("clicked", self.on_stop)
            status_row.pack_start(self.stop_button, False, False, 0)
            root.pack_start(status_row, False, False, 0)

            hint = Gtk.Label(
                label=(
                    "While it works, Freefall sends your screen to the chosen model's provider. "
                    "In Try and Guide do not move the mouse or type (it stops). Esc twice or «Stop task» stops it. "
                    "Voice («Talk») uses DeepSeek ASR and needs DEEPSEEK_API_KEY."
                )
            )
            hint.set_name("hint")
            hint.set_line_wrap(True)
            hint.set_halign(Gtk.Align.START)
            root.pack_start(hint, False, False, 0)

            self.entry.grab_focus()

        # ----------------------------------------------------------- helpers
        def append_output(self, text: str):
            buf = self.textview.get_buffer()
            buf.insert(buf.get_end_iter(), text)
            self.textview.scroll_to_mark(buf.get_insert(), 0.05, False, 0.0, 1.0)
            return False

        def set_status(self, text: str):
            self.status_label.set_text(text)

        def current_mode(self) -> str:
            for key in ("background", "guide", "dry-run"):
                if self.mode_radios[key].get_active():
                    return key
            return "dry-run"

        def mode_label(self) -> str:
            return dict(MODES)[self.current_mode()]

        def app_name(self) -> str:
            try:
                return (self.app_combo.get_child().get_text() or "").strip()
            except Exception:
                return (self.app_combo.get_active_text() or "").strip()

        def populate_apps(self):
            current = self.app_name() or "chrome"
            try:
                self.app_combo.remove_all()
                for name in running_apps():
                    self.app_combo.append_text(name)
                self.app_combo.get_child().set_text(current)
            except Exception:
                pass

        def refresh_model_label(self):
            entry = current_model_entry(self.state)
            self.subtitle.set_text(f"{entry['label']} · {entry['spec']} · Linux preview")
            self.subtitle.set_tooltip_text(f"Current model: {entry['spec']}")
            self.set_title(f"Freefall — {entry['label']}")

        def update_controls(self):
            idle = not (self.busy or self.recording or self.transcribing)
            self.entry.set_sensitive(idle)
            self.send_button.set_sensitive(idle)
            self.models_button.set_sensitive(idle)
            self.timeout_spin.set_sensitive(idle)
            for rb in self.mode_radios.values():
                rb.set_sensitive(idle)
            bg = self.current_mode() == "background"
            self.app_combo.set_sensitive(idle and bg)
            self.app_refresh.set_sensitive(idle and bg)
            self.mic_button.set_sensitive(idle or self.recording)
            self.stop_button.set_sensitive(self.busy)
            if self.recording:
                self.mic_label.set_text("Stop")
                self.mic_image.set_from_icon_name("media-playback-stop", Gtk.IconSize.BUTTON)
            elif self.transcribing:
                self.mic_label.set_text("Transcribing…")
                self.mic_image.set_from_icon_name("media-record", Gtk.IconSize.BUTTON)
            else:
                self.mic_label.set_text("Talk")
                self.mic_image.set_from_icon_name("audio-input-microphone", Gtk.IconSize.BUTTON)

        def on_mode_toggled(self, *_):
            if self._loading_mode:
                return
            mode = self.current_mode()
            self.mode_help.set_text(MODE_HELP[mode])
            if mode == "background":
                self.populate_apps()
            self.update_controls()

        def on_clear(self, *_):
            self.textview.get_buffer().set_text("")

        # ------------------------------------------------------------ models
        def apply_model(self, entry: dict):
            self.state["current"] = entry["spec"]
            save_ui_state(self.state)
            save_config(provider=entry["spec"], base_urls=self.state.get("base_urls") or {})
            self.refresh_model_label()

        def open_models_dialog(self, *_):
            dlg = Gtk.Dialog(title="Models and keys", transient_for=self, modal=True)
            dlg.set_default_size(760, 660)
            dlg.add_buttons("Close", Gtk.ResponseType.CLOSE)
            content = dlg.get_content_area()
            content.set_border_width(12)
            content.set_spacing(9)

            current_label = Gtk.Label()
            current_label.set_halign(Gtk.Align.START)
            content.pack_start(current_label, False, False, 0)

            def refresh_current():
                e = current_model_entry(self.state)
                current_label.set_markup(
                    f"<b>Current model:</b> {GLib.markup_escape_text(e['label'])} "
                    f"<tt>{GLib.markup_escape_text(e['spec'])}</tt>"
                )

            refresh_current()

            lbl = Gtk.Label(label="Saved models (press «Use» to switch):")
            lbl.set_halign(Gtk.Align.START)
            content.pack_start(lbl, False, False, 0)

            sw = Gtk.ScrolledWindow()
            sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            sw.set_size_request(-1, 150)
            listbox = Gtk.ListBox()
            listbox.set_selection_mode(Gtk.SelectionMode.NONE)
            sw.add(listbox)
            content.pack_start(sw, False, False, 0)

            def refresh_list():
                for ch in listbox.get_children():
                    listbox.remove(ch)
                for m in list(self.state["models"]):
                    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
                    is_cur = m["spec"] == self.state["current"]
                    name = Gtk.Label()
                    name.set_markup(
                        ("<b>✓ " if is_cur else "<b>") + GLib.markup_escape_text(m.get("label") or m["spec"]) + "</b>"
                    )
                    name.set_halign(Gtk.Align.START)
                    spec = Gtk.Label(label=m["spec"])
                    spec.set_halign(Gtk.Align.START)
                    texts.pack_start(name, False, False, 0)
                    texts.pack_start(spec, False, False, 0)
                    row.pack_start(texts, True, True, 4)
                    if is_cur:
                        row.pack_end(Gtk.Label(label="In use"), False, False, 4)
                    else:
                        use_btn = Gtk.Button(label="Use")
                        use_btn.connect("clicked", on_use, m)
                        row.pack_end(use_btn, False, False, 0)
                        del_btn = Gtk.Button(label="Remove")
                        del_btn.connect("clicked", on_delete, m)
                        row.pack_end(del_btn, False, False, 0)
                    listbox.add(row)
                listbox.show_all()

            def on_use(_btn, m):
                self.apply_model(m)
                refresh_current()
                refresh_list()
                self.set_status(f"Model: {m.get('label') or m['spec']} ({m['spec']})")

            def on_delete(_btn, m):
                if m["spec"] == self.state["current"]:
                    return
                self.state["models"] = [x for x in self.state["models"] if x["spec"] != m["spec"]]
                save_ui_state(self.state)
                refresh_list()

            refresh_list()
            content.pack_start(Gtk.Separator(), False, False, 4)

            add_lbl = Gtk.Label()
            add_lbl.set_markup("<b>Add or update a model</b>")
            add_lbl.set_halign(Gtk.Align.START)
            content.pack_start(add_lbl, False, False, 0)

            grid = Gtk.Grid(column_spacing=8, row_spacing=6)
            content.pack_start(grid, False, False, 0)

            def row_label(row: int, text: str):
                lab = Gtk.Label(label=text)
                lab.set_halign(Gtk.Align.END)
                grid.attach(lab, 0, row, 1, 1)

            row_label(0, "Provider:")
            vendor_combo = Gtk.ComboBoxText()
            for vid, vlabel, _, _ in VENDOR_INFO:
                vendor_combo.append(vid, vlabel)
            grid.attach(vendor_combo, 1, 0, 2, 1)

            row_label(1, "Model:")
            model_combo = Gtk.ComboBoxText.new_with_entry()
            try:
                model_combo.get_child().set_placeholder_text("model id, e.g. deepseek-flash")
                model_combo.get_child().set_width_chars(32)
            except Exception:
                pass
            grid.attach(model_combo, 1, 1, 2, 1)

            row_label(2, "Name (optional):")
            name_entry = Gtk.Entry()
            name_entry.set_placeholder_text("e.g. DeepSeek V4.1 Flash")
            name_entry.set_hexpand(True)
            grid.attach(name_entry, 1, 2, 2, 1)

            row_label(3, "Base URL (local servers):")
            url_entry = Gtk.Entry()
            url_entry.set_placeholder_text("e.g. http://localhost:11434/v1")
            grid.attach(url_entry, 1, 3, 2, 1)

            key_label = Gtk.Label(label="API key:")
            key_label.set_halign(Gtk.Align.END)
            grid.attach(key_label, 0, 4, 1, 1)
            key_entry = Gtk.Entry()
            key_entry.set_visibility(False)
            key_entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
            key_entry.set_hexpand(True)
            grid.attach(key_entry, 1, 4, 2, 1)

            form_msg = Gtk.Label()
            form_msg.set_halign(Gtk.Align.START)
            form_msg.set_line_wrap(True)
            content.pack_start(form_msg, False, False, 0)

            note = Gtk.Label(
                label=(
                    "The chosen model is written to ~/.config/freefall/config.toml. "
                    "Keys are never written to disk: a key typed here is kept in this window's environment only; "
                    "export it in your shell (e.g. OPENAI_API_KEY) to keep it between launches. "
                    "Voice («Talk») uses DeepSeek ASR and needs DEEPSEEK_API_KEY. "
                    "Models without vision (e.g. deepseek-v4-pro) cannot plan from the screen."
                )
            )
            note.set_name("hint")
            note.set_line_wrap(True)
            note.set_max_width_chars(80)
            note.set_halign(Gtk.Align.START)
            content.pack_start(note, False, False, 0)

            def set_msg(text: str, error: bool = False):
                color = "#c0392b" if error else "#2e7d32"
                form_msg.set_markup(f'<span foreground="{color}">{GLib.markup_escape_text(text)}</span>')

            def update_vendor_fields(*_):
                idx = vendor_combo.get_active()
                if idx < 0:
                    return
                vid, _, suggestions, is_local = VENDOR_INFO[idx]
                model_combo.remove_all()
                for s in suggestions:
                    model_combo.append_text(s)
                if suggestions:
                    model_combo.set_active(0)
                else:
                    try:
                        model_combo.get_child().set_text("")
                    except Exception:
                        pass
                url_entry.set_sensitive(is_local)
                if is_local:
                    custom = (self.state.get("base_urls") or {}).get(vid)
                    url_entry.set_text(custom or BASE_URL_DEFAULTS.get(vid, ""))
                else:
                    url_entry.set_text("")
                var = KEY_ENVS.get(vid)
                if var:
                    key_label.set_text(f"API key ({var}):")
                    key_entry.set_sensitive(True)
                    if os.environ.get(var):
                        key_entry.set_placeholder_text("Set in this environment; leave empty to keep it")
                    else:
                        key_entry.set_placeholder_text(f"Paste {var} for this session")
                else:
                    key_label.set_text("API key:")
                    key_entry.set_sensitive(False)
                    key_entry.set_placeholder_text("No key needed")
                key_entry.set_text("")

            def on_save(_btn):
                idx = vendor_combo.get_active()
                if idx < 0:
                    set_msg("Pick a provider.", True)
                    return
                vid, _, _, is_local = VENDOR_INFO[idx]
                try:
                    model = (model_combo.get_child().get_text() or "").strip()
                except Exception:
                    model = (model_combo.get_active_text() or "").strip()
                if not model:
                    set_msg("Type the model id.", True)
                    return
                spec = f"{vid}:{model}"
                label = name_entry.get_text().strip() or label_for(spec)
                var = KEY_ENVS.get(vid)
                key = key_entry.get_text().strip()
                if key and var:
                    os.environ[var] = key
                base_url = url_entry.get_text().strip() if is_local else ""
                if is_local:
                    urls = self.state.setdefault("base_urls", {})
                    if base_url:
                        urls[vid] = base_url
                    else:
                        urls.pop(vid, None)
                entry = {"spec": spec, "vendor": vid, "model": model, "label": label}
                self.state["models"] = [m for m in self.state["models"] if m["spec"] != spec]
                self.state["models"].append(entry)
                try:
                    self.apply_model(entry)
                except Exception as exc:
                    set_msg(f"Could not save the configuration: {exc}", True)
                    return
                refresh_current()
                refresh_list()
                key_entry.set_text("")
                update_vendor_fields()
                set_msg(f"Saved and in use: {label} ({spec})")
                self.set_status(f"Model: {label} ({spec})")

            save_btn = Gtk.Button(label="Save and use")
            save_btn.connect("clicked", on_save)
            grid.attach(save_btn, 1, 5, 1, 1)
            vendor_combo.connect("changed", update_vendor_fields)
            vendor_combo.set_active(0)
            update_vendor_fields()

            content.pack_start(Gtk.Separator(), False, False, 4)

            dec_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            dec_row.pack_start(Gtk.Label(label="Safety check (decider):"), False, False, 0)
            dec_combo = Gtk.ComboBoxText()
            cur_dec = str(read_config().get("decider") or "local")
            options = list(DECIDERS)
            if cur_dec not in [k for k, _ in options]:
                options.append((cur_dec, cur_dec))
            for k, text in options:
                dec_combo.append(k, text)
            dec_combo.set_active([k for k, _ in options].index(cur_dec))
            dec_row.pack_start(dec_combo, True, True, 0)
            content.pack_start(dec_row, False, False, 0)
            loading_dec = {"v": True}

            def on_dec_changed(*_):
                if loading_dec["v"]:
                    return
                key = dec_combo.get_active_id()
                if not key:
                    return
                try:
                    save_config(decider=key)
                    set_msg(f"Safety check: {key}")
                except Exception as exc:
                    set_msg(f"Could not save the decider: {exc}", True)

            dec_combo.connect("changed", on_dec_changed)
            loading_dec["v"] = False

            dlg.show_all()
            dlg.run()
            dlg.destroy()
            self.entry.grab_focus()

        # ------------------------------------------------------------- send
        def ask_consent(self, recipients: list[str]) -> bool:
            names = ", ".join(recipients)
            dlg = Gtk.MessageDialog(
                transient_for=self,
                modal=True,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.YES_NO,
                text="Allow Freefall to share your screen with these services?",
            )
            dlg.format_secondary_text(
                f"While it works, Freefall sends your screen, the text of the app you use and what you type to: "
                f"{names}. Nothing is sent before you accept. You can stop it with Esc twice or «Stop task»."
            )
            resp = dlg.run()
            dlg.destroy()
            return resp == Gtk.ResponseType.YES

        def on_send(self, *_):
            if self.busy or self.recording or self.transcribing:
                return
            text = self.entry.get_text().strip()
            if not text:
                self.set_status("Type a task or use the microphone")
                return
            mode = self.current_mode()
            app = ""
            if mode == "background":
                app = self.app_name()
                if not app:
                    self.set_status("Type the app name (e.g. chrome)")
                    try:
                        self.app_combo.get_child().grab_focus()
                    except Exception:
                        pass
                    return
            cfg = read_config()
            entry = current_model_entry(self.state)
            provider = entry["spec"]
            decider = str(cfg.get("decider") or "local")
            stt = str(cfg.get("stt") or "deepseek:asr")
            base_urls = dict(cfg.get("base_urls") or {})
            base_urls.update(self.state.get("base_urls") or {})
            extra = []
            missing = missing_recipients(provider, decider, stt, base_urls)
            if missing:
                if not self.ask_consent(missing):
                    self.set_status("Cancelled")
                    return
                extra.append("--yes")

            seconds = int(self.timeout_spin.get_value())
            cmd = [freefall_bin(), "--text", text, "--seconds", str(seconds), "--mode", mode]
            if mode == "background":
                cmd += ["--private", app]
            if os.environ.get("FREEFALL_UI_FAKE") == "1":
                cmd.append("--fake")
            cmd += extra

            desc = f"{self.mode_label()} · model: {provider}"
            if app:
                desc += f" · app: {app}"
            buf = self.textview.get_buffer()
            buf.set_text(f"▶ {text}\n  [{desc}]\n\n")
            self.entry.set_text("")
            self.busy = True
            self.stopping = False
            self.set_status("Working… (Esc twice or «Stop task» to stop)")
            self.update_controls()

            env = os.environ.copy()
            env["HOME"] = str(HOME)
            env.setdefault("DISPLAY", os.environ.get("DISPLAY", ":0"))
            try:
                self.proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                    cwd=str(HOME),
                    env=env,
                    start_new_session=True,
                )
            except Exception as exc:
                self.busy = False
                self.proc = None
                self.append_output(f"error: could not start Freefall: {exc}\n")
                self.set_status("Error")
                self.update_controls()
                return
            threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()

        def _reader(self, proc):
            try:
                for line in proc.stdout:
                    GLib.idle_add(self.append_output, line)
            except Exception:
                pass
            rc = proc.wait()
            GLib.idle_add(self._proc_done, rc)

        def _proc_done(self, rc: int):
            self.proc = None
            self.busy = False
            if self.stopping:
                self.set_status("Stopped")
            elif rc == 0:
                self.set_status("Ready")
            else:
                self.append_output(f"\n[exited with code {rc}]\n")
                self.set_status(f"Exited with code {rc}")
            self.stopping = False
            self.update_controls()
            self.entry.grab_focus()
            return False

        def on_stop(self, *_):
            proc = self.proc
            if not proc:
                return
            self.stopping = True
            self.set_status("Stopping…")
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass

            def force_kill():
                if self.proc is proc and proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except Exception:
                        pass
                return False

            GLib.timeout_add(3000, force_kill)

        # ------------------------------------------------------- microphone
        def start_recording(self):
            fd, path = tempfile.mkstemp(prefix="freefall-voice-", suffix=".wav")
            os.close(fd)
            self.rec_file = path
            try:
                self.rec_proc = subprocess.Popen(
                    ["arecord", "-q", "-D", "default", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "wav", path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                )
            except Exception as exc:
                self.rec_proc = None
                self.rec_file = None
                self.set_status(f"Could not open the microphone: {exc}")
                try:
                    os.unlink(path)
                except OSError:
                    pass
                return
            time.sleep(0.15)
            if self.rec_proc.poll() is not None:
                err = ""
                try:
                    err = (self.rec_proc.stderr.read() or b"").decode("utf-8", "replace").strip()
                except Exception:
                    pass
                self.rec_proc = None
                self.set_status("Could not open the microphone" + (f": {err}" if err else ""))
                try:
                    os.unlink(path)
                except OSError:
                    pass
                self.rec_file = None
                return
            self.recording = True
            self.update_controls()
            self.set_status("Recording… speak now and click «Stop» when done")
            self.rec_timer = GLib.timeout_add_seconds(115, self._auto_stop_mic)

        def _auto_stop_mic(self):
            self.rec_timer = 0
            if self.recording:
                self.stop_recording()
            return False

        def stop_recording(self):
            proc = self.rec_proc
            self.recording = False
            if self.rec_timer:
                GLib.source_remove(self.rec_timer)
                self.rec_timer = 0
            if proc and proc.poll() is None:
                try:
                    proc.send_signal(signal.SIGINT)
                except Exception:
                    pass
                try:
                    proc.wait(timeout=2)
                except Exception:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
            self.rec_proc = None
            path = self.rec_file
            self.rec_file = None
            if not path or not os.path.exists(path) or os.path.getsize(path) < 1000:
                self.set_status("No audio was recorded")
                self.update_controls()
                if path:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
                return
            self.transcribing = True
            self.update_controls()
            self.set_status("Transcribing voice…")
            base_urls = dict(read_config().get("base_urls") or {})
            base_urls.update(self.state.get("base_urls") or {})
            threading.Thread(target=self._transcribe_thread, args=(path, base_urls), daemon=True).start()

        def _transcribe_thread(self, path: str, base_urls: dict):
            try:
                text = transcribe_wav(path, base_urls)
                err = None
            except Exception as exc:
                text, err = None, str(exc)
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass
            GLib.idle_add(self._transcribed, text, err)

        def _transcribed(self, text, err):
            self.transcribing = False
            if err:
                self.set_status(f"Transcription failed: {err}")
                self.append_output(f"\n[voice error: {err}]\n")
            elif text:
                self.entry.set_text(text)
                self.set_status("Voice transcribed — review the text and press Send")
                self.entry.grab_focus()
                self.entry.set_position(-1)
            else:
                self.set_status("Speech was not understood; try again")
            self.update_controls()
            return False

        def on_mic(self, *_):
            if self.recording:
                self.stop_recording()
            elif not (self.busy or self.transcribing):
                self.start_recording()

        # ------------------------------------------------------------ close
        def on_close(self, *_):
            if self.recording:
                self.stop_recording()
            proc = self.proc
            if proc and proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except Exception:
                    pass
            rec = self.rec_proc
            if rec and rec.poll() is None:
                try:
                    rec.terminate()
                except Exception:
                    pass
            Gtk.main_quit()
            return False

    win = FreefallWindow()
    win.show_all()
    win.update_controls()
    Gtk.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
