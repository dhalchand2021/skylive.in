"""App-wide state, brain process, WebSocket session, history, and settings.
Port of AppState.swift, BrainLaunch.swift, ModelChoice.swift, AgentAccounts.swift.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import mss
from PIL import Image
from PyQt6.QtCore import QTimer, QObject, QRectF, pyqtSignal
from PyQt6.QtWidgets import QApplication

from .buddy_model import BuddyModel
from .draw_model import DrawItem, DrawingStore
from .theme import BuddyConfig, BuddySpeed, BuddyState
from .x11_native import (
    get_pointer_pos,
    open_app_or_url,
    send_click,
    send_drag,
    send_key,
    send_key_down,
    send_key_up,
    send_mouse_down,
    send_mouse_up,
    send_move,
    send_scroll,
    send_type,
)


CONFIG_DIR = Path.home() / ".config" / "freefall"
DATA_DIR = Path.home() / ".local" / "share" / "freefall"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
KEYS_FILE = CONFIG_DIR / "keys.json"
HISTORY_FILE = DATA_DIR / "history.json"


@dataclass
class ProviderInfo:
    name: str
    spec_prefix: str
    default_model: str
    key_account: str | None
    key_hint: str
    default_base_url: str = ""
    scripted: bool = False
    company: str | None = None


PROVIDERS: list[ProviderInfo] = [
    ProviderInfo("Demo", "fake", "demo", None, "", "", scripted=True, company=None),
    ProviderInfo(
        "OpenAI",
        "openai",
        "gpt-5.4-mini",
        "OPENAI_API_KEY",
        "platform.openai.com",
        "https://api.openai.com/v1",
        company="OpenAI",
    ),
    ProviderInfo(
        "Anthropic",
        "anthropic",
        "claude-sonnet-4-6",
        "ANTHROPIC_API_KEY",
        "console.anthropic.com",
        "https://api.anthropic.com/v1",
        company="Anthropic",
    ),
    ProviderInfo(
        "Gemini",
        "gemini",
        "gemini-2.5-flash",
        "GEMINI_API_KEY",
        "aistudio.google.com",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        company="Google",
    ),
    ProviderInfo(
        "OpenRouter",
        "openrouter",
        "anthropic/claude-sonnet-4.6",
        "OPENROUTER_API_KEY",
        "openrouter.ai/keys",
        "https://openrouter.ai/api/v1",
        company="OpenRouter",
    ),
    ProviderInfo(
        "DeepSeek",
        "deepseek",
        "deepseek-chat",
        "DEEPSEEK_API_KEY",
        "platform.deepseek.com",
        "https://api.deepseek.com/v1",
        company="DeepSeek",
    ),
    ProviderInfo("Local", "ollama", "qwen2.5-vl", None, "ollama.com", "http://127.0.0.1:11434/v1", company=None),
    ProviderInfo("ChatGPT", "codex", "gpt-5.4", None, "chatgpt.com", "", company="OpenAI"),
]


def provider_named(name: str) -> ProviderInfo:
    for p in PROVIDERS:
        if p.name.lower() == name.lower():
            return p
    return PROVIDERS[0]


LOCAL_SPEECH_MODELS: list[dict[str, Any]] = [
    {
        "id": "parakeet:v3",
        "name": "Parakeet v3",
        "size": "670 MB",
        "recommended": True,
        "note": "Recommended. Accurate and quick, 25 European languages.",
    },
    {
        "id": "canary:180m-flash",
        "name": "Canary 180M Flash",
        "size": "580 MB",
        "recommended": False,
        "note": "Fastest, but misses more words. English, French, German or Spanish.",
    },
    {
        "id": "whisper:small",
        "name": "Whisper Small",
        "size": "250 MB",
        "recommended": False,
        "note": "Smallest, 99 languages. Weak on single words.",
    },
    {
        "id": "whisper:turbo",
        "name": "Whisper Turbo",
        "size": "1.1 GB",
        "recommended": False,
        "note": "Accurate, 99 languages. Uses up to 4 GB of memory.",
    },
]

LOCAL_TTS_MODELS: list[dict[str, Any]] = [
    {"id": "edge:brian", "name": "Edge Voice (Brian Multilingual)", "size": "Online · Fast"},
    {"id": "kokoro:v1", "name": "Kokoro v1.0 TTS (Offline)", "size": "338 MB"},
    {"id": "system", "name": "System (spd-say)", "size": "Built-in"},
]


@dataclass
class Step:
    id: str
    line: str
    text: str
    status: str = "done"  # done | active | waiting | todo | failed
    ok: bool = True
    via: str = ""
    see: float | None = None
    send: float | None = None
    think: float | None = None
    act: float | None = None
    app: float | None = None
    check: float | None = None
    waited_ms: float | None = None

    @property
    def total_ms(self) -> float:
        return sum(v for v in (self.see, self.send, self.think, self.act, self.app, self.check) if v is not None)


@dataclass
class TaskRecord:
    id: str
    title: str
    state: str  # active | queued | done | stopped
    started: float  # epoch seconds
    mode: str
    run: str | None = None
    ended: float | None = None
    notes: list[str] = field(default_factory=list)
    steps: list[Step] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return max(0.0, (self.ended or time.time()) - self.started)

    @property
    def landed(self) -> bool:
        return self.state == "done" and all(step.ok for step in self.steps)


class AppState(QObject):
    """Central reactive state for the Linux Freefall app."""

    changed = pyqtSignal()
    openOnboardingRequested = pyqtSignal()
    openSettingsRequested = pyqtSignal()
    openHistoryRequested = pyqtSignal()
    speechStatusChanged = pyqtSignal()
    ttsStatusChanged = pyqtSignal()
    modelsFetched = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        DATA_DIR.mkdir(parents=True, exist_ok=True)

        self._settings = self._load_json(SETTINGS_FILE, {})
        self._keys = self._load_json(KEYS_FILE, {})
        self.tasks: list[TaskRecord] = self._load_history()

        self.mode: str = self._settings.get("mode", "background")
        raw_brain = str(self._settings.get("brain_url", "ws://127.0.0.1:8765/v1/session")).strip()
        if not raw_brain.startswith(("ws://", "wss://")):
            raw_brain = "ws://127.0.0.1:8765/v1/session"
        elif urlparse(raw_brain).path in ("", "/"):
            raw_brain = raw_brain.rstrip("/") + "/v1/session"
        self.brain_url: str = raw_brain
        self.provider: str = self._settings.get("provider", "Demo")
        self.model: str = self._settings.get("model", provider_named(self.provider).default_model)
        self.base_urls: dict[str, str] = dict(self._settings.get("base_urls") or {})
        self.drive_consent: bool = bool(self._settings.get("drive_consent", False))
        self.confirm_risky: bool = bool(self._settings.get("confirm_risky", True))
        self.countdown: int = int(self._settings.get("countdown", 5))
        self.speed: float = float(self._settings.get("speed", 0.5))
        self.show_buddy: bool = bool(self._settings.get("show_buddy", True))
        self.follow_cursor: bool = bool(self._settings.get("follow_cursor", True))
        self.drawing_on: bool = bool(self._settings.get("drawing_on", True))
        self.drawings_visible: bool = bool(self._settings.get("drawings_visible", True))
        self.cursor_speed: str = self._settings.get("cursor_speed", "normal")
        self.pointer_tolerance: str = self._settings.get("pointer_tolerance", "standard")
        self.auto_start_brain: bool = bool(self._settings.get("auto_start_brain", True))
        self.capture_mode: str = self._settings.get("capture_mode", "screen")  # screen | app
        self.private_app = ""  # Window IDs must be selected anew after restart.
        self._target = None
        self.remember_memory: bool = bool(self._settings.get("remember_memory", True))
        self.voice_on: bool = bool(self._settings.get("voice_on", False))
        self.voice_engine: str = self._settings.get("voice_engine", "system")
        self.speech_model: str = self._settings.get("speech_model", "")
        self.tts_model: str = self._settings.get("tts_model", "edge:brian")
        self.onboarded: bool = bool(self._settings.get("onboarded", False))
        self.disclosure_accepted: bool = bool(self._settings.get("disclosure_accepted", False))
        self.onboarding_resume_step: str | None = self._settings.get("onboarding_resume_step", None)
        self.talk_shortcut: str = self._settings.get("talk_shortcut", "Ctrl+Space")
        self.open_shortcut: str = self._settings.get("open_shortcut", "Ctrl+Shift+Space")
        self.local_base_url: str = self._settings.get("local_base_url", "http://127.0.0.1:11434/v1")

        # Runtime UI state
        self.status: str = "off"  # off | connecting | connected | unreachable
        self.brain_note: str | None = None
        self.draft: str = ""
        self.live: bool = False
        self.live_detail: str | None = None
        self.listening: bool = False
        self.answer: str | None = None
        self.answer_is_problem: bool = False
        self.answer_note: str | None = None
        self.session_id: str | None = None

        self.agent_accounts: dict[str, str] = {}
        self.speech_states: dict[str, str] = {m["id"]: "checking" for m in LOCAL_SPEECH_MODELS}
        self.speech_progress: dict[str, float] = {}
        self.speech_errors: dict[str, str] = {}
        self.speech_working: str | None = None
        self._speech_proc: subprocess.Popen | None = None
        self.tts_states: dict[str, str] = {"edge:brian": "ready", "kokoro:v1": "checking", "system": "ready"}
        self.tts_progress: dict[str, float] = {}
        self.tts_errors: dict[str, str] = {}
        self.tts_working: str | None = None
        self._tts_cancel_flag = threading.Event()
        self._kokoro_engine: Any = None
        self.fetched_models: list[str] = []
        self.fetch_status: str = ""  # "" | "fetching" | "ok" | "error"
        self.fetch_error: str | None = None

        self.buddy = BuddyModel(get_pointer_pos())
        self.buddy.visible = self.show_buddy
        self.buddy.follow_pointer = self.follow_cursor
        self.buddy.on_stop = self.stop
        self.buddy.on_confirm = self._send_confirm_reply
        BuddyConfig.speed = (
            BuddySpeed(self.cursor_speed) if self.cursor_speed in ("slow", "normal", "fast") else BuddySpeed.NORMAL
        )

        self.drawing = DrawingStore()
        self.drawing.paused = not self.drawing_on

        self._brain_proc: subprocess.Popen | None = None
        self._ws_thread: threading.Thread | None = None
        self._connect_generation = 0
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._ws_conn: Any = None
        self._stop_ws = threading.Event()
        self._frame_seq: int = 0
        self._audio_seq: int = 0
        self._mic_stream: Any = None
        self._first_frame_sent = False
        self._turn_pending = False
        self._action_error = ""
        self._preview_only = False
        self._said_in_current_task = False
        self._awaiting_voice_transcript = False
        self.last_transcript: str | None = None
        self._pending_asks: list[str] = []
        self._latest_shot_size: tuple[int, int] = (1280, 720)
        self._latest_display_size: tuple[int, int] = (1920, 1080)

    # MARK: Persistence

    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        try:
            if path.exists():
                return json.loads(path.read_text("utf-8"))
        except Exception:
            pass
        return default

    def save_settings(self) -> None:
        data = {
            "mode": self.mode,
            "brain_url": self.brain_url,
            "provider": self.provider,
            "model": self.model,
            "base_urls": self.base_urls,
            "drive_consent": self.drive_consent,
            "confirm_risky": self.confirm_risky,
            "countdown": self.countdown,
            "speed": self.speed,
            "show_buddy": self.show_buddy,
            "follow_cursor": self.follow_cursor,
            "drawing_on": self.drawing_on,
            "drawings_visible": self.drawings_visible,
            "cursor_speed": self.cursor_speed,
            "pointer_tolerance": self.pointer_tolerance,
            "auto_start_brain": self.auto_start_brain,
            "capture_mode": self.capture_mode,
            "private_app": self.private_app,
            "remember_memory": self.remember_memory,
            "voice_on": self.voice_on,
            "voice_engine": self.voice_engine,
            "speech_model": self.speech_model,
            "tts_model": self.tts_model,
            "onboarded": self.onboarded,
            "disclosure_accepted": self.disclosure_accepted,
            "onboarding_resume_step": self.onboarding_resume_step,
            "talk_shortcut": self.talk_shortcut,
            "open_shortcut": self.open_shortcut,
            "local_base_url": self.local_base_url,
        }
        try:
            SETTINGS_FILE.write_text(json.dumps(data, indent=2), "utf-8")
        except Exception:
            pass

    def _load_history(self) -> list[TaskRecord]:
        raw = self._load_json(HISTORY_FILE, [])
        out: list[TaskRecord] = []
        for item in raw:
            try:
                steps = [Step(**s) for s in item.get("steps", [])]
                st = item["state"]
                if st in ("active", "queued"):
                    st = "stopped"
                out.append(
                    TaskRecord(
                        id=item["id"],
                        title=item["title"],
                        state=st,
                        started=float(item["started"]),
                        mode=item.get("mode", "background"),
                        run=item.get("run"),
                        ended=item.get("ended") or (float(item["started"]) if st == "stopped" else None),
                        notes=item.get("notes", []),
                        steps=steps,
                    )
                )
            except Exception:
                continue
        return out

    def save_history(self) -> None:
        try:
            raw = []
            for t in self.tasks[:200]:
                d = asdict(t)
                raw.append(d)
            HISTORY_FILE.write_text(json.dumps(raw, indent=2), "utf-8")
        except Exception:
            pass

    def key_is_saved(self, account: str | None) -> bool:
        if not account:
            return True
        return bool(self._keys.get(account) or os.environ.get(account))

    def get_key(self, account: str) -> str | None:
        return self._keys.get(account) or os.environ.get(account)

    def save_key(self, account: str, value: str) -> None:
        self._keys[account] = value.strip()
        KEYS_FILE.write_text(json.dumps(self._keys, indent=2), "utf-8")
        try:
            os.chmod(KEYS_FILE, 0o600)
        except Exception:
            pass
        self.changed.emit()

    # MARK: Computed properties

    @property
    def current(self) -> TaskRecord | None:
        if not self.session_id:
            return None
        prefix = f"{self.session_id}/"
        for t in self.tasks:
            if t.state == "active" and (t.run or "").startswith(prefix):
                return t
        return None

    @property
    def recent(self) -> list[TaskRecord]:
        return [t for t in self.tasks if t.state != "active"][:4]

    def recipients(self) -> list[str]:
        p = provider_named(self.provider)
        out: list[str] = []
        if p.company:
            out.append(p.company)
        if not self.speech_model and self.key_is_saved("OPENAI_API_KEY") and "OpenAI" not in out:
            out.append("OpenAI")
        return out

    @property
    def sending_text(self) -> str:
        if self.single_window and not self.private_app:
            return "No window selected · Capture paused"
        what = f"Only {self.private_app}" if self.single_window else "Your screen"
        r = self.recipients()
        if not r:
            return f"{what} stays on this Linux machine"
        return f"{what} goes to {', '.join(r)}"

    @property
    def disclosure_text(self) -> str:
        r = self.recipients()
        if not r:
            return (
                "Freefall sends screenshots and what you ask to the model running on this machine. Nothing leaves it."
            )
        return (
            f"Freefall sends screenshots of your screen and what you ask to {', '.join(r)} "
            f"while a task is running. Press Esc twice at any time to stop."
        )

    @property
    def model_offer(self) -> dict[str, str] | None:
        p = provider_named(self.provider)
        if p.scripted:
            return {
                "title": "Use a real model",
                "note": "You are on the Demo model. It plans and clicks nothing.",
            }
        if p.key_account and not self.key_is_saved(p.key_account):
            return {
                "title": f"Add {p.name} key",
                "note": f"{p.name} needs an API key before it can run.",
            }
        return None

    # MARK: Mutators

    @property
    def single_window(self):
        return self.mode == "background" or self.capture_mode == "app"

    def choose_window(self, label):
        if label == self.private_app and self.status == "connected":
            return
        self.private_app = label
        self._pending_asks.clear()
        self._first_frame_sent = False
        self.changed.emit()
        if self.single_window:
            self.reconnect()

    def set_mode(self, mode: str) -> None:
        if mode == "drive" and not self.drive_consent:
            return
        if mode != self.mode:
            self._pending_asks.clear()
            self._action_error = ""
            self._preview_only = False
            self.mode = mode
            self.save_settings()
            self.changed.emit()
            self.reconnect()

    def choose_model(self, provider_name: str) -> None:
        p = provider_named(provider_name)
        self.provider = p.name
        self.model = p.default_model
        self.save_settings()
        self.changed.emit()
        if self.status == "connected":
            self.restart_brain()

    def accept_disclosure(self) -> None:
        self.disclosure_accepted = True
        self.save_settings()
        self.changed.emit()

    def set_show_buddy(self, on: bool) -> None:
        self.show_buddy = on
        self.buddy.visible = on
        self.save_settings()
        self.changed.emit()

    def set_follow_cursor(self, on: bool) -> None:
        self.follow_cursor = on
        self.buddy.follow_pointer = on
        self.save_settings()
        self.changed.emit()

    def set_drawing_on(self, on: bool) -> None:
        self.drawing_on = on
        self.drawing.paused = not on
        if not on:
            self.drawing.clear()
        self.save_settings()
        self.changed.emit()

    def set_cursor_speed(self, spd: str) -> None:
        self.cursor_speed = spd
        BuddyConfig.speed = BuddySpeed(spd) if spd in ("slow", "normal", "fast") else BuddySpeed.NORMAL
        self.save_settings()
        self.changed.emit()

    # MARK: Brain process & WebSocket

    def _provider_spec(self) -> str:
        p = provider_named(self.provider)
        if p.scripted:
            return "fake:demo"
        custom_url = self.base_urls.get(p.name, "").strip().rstrip("/")
        if p.name == "OpenAI" and custom_url and custom_url != p.default_base_url:
            return f"openai-compatible:{self.model}"
        return f"{p.spec_prefix}:{self.model}"

    def _port_open(self, host: str, port: int) -> bool:
        try:
            with socket.create_connection((host, port), timeout=0.4):
                return True
        except OSError:
            return False

    def ensure_brain_running(self) -> None:
        parsed = urlparse(self.brain_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 8765
        if host in ("127.0.0.1", "localhost", "::1") and self.auto_start_brain:
            if not self._port_open(host, port):
                self._launch_brain(host, port)

    def base_url_for(self, provider_name: str | None = None) -> str:
        p = provider_named(provider_name or self.provider)
        return self.base_urls.get(p.name, p.default_base_url)

    def set_base_url(self, provider_name: str, url: str) -> None:
        clean = url.strip().rstrip("/")
        if clean:
            self.base_urls[provider_name] = clean
        else:
            self.base_urls.pop(provider_name, None)
        self.save_settings()

    def _launch_brain(self, host: str, port: int) -> None:
        self.stop_brain()
        env = os.environ.copy()
        for k, v in self._keys.items():
            if v:
                env[k] = v
        p = provider_named(self.provider)
        custom_url = self.base_urls.get(p.name, "").strip().rstrip("/")
        spec = self._provider_spec()
        if custom_url:
            vendor_key = (
                "OPENAI_COMPATIBLE"
                if spec.startswith("openai-compatible:")
                else p.spec_prefix.upper().replace("-", "_")
            )
            env[f"FREEFALL_{vendor_key}_BASE_URL"] = custom_url
            if spec.startswith("openai-compatible:") and p.key_account:
                kval = self.get_key(p.key_account)
                if kval:
                    env["OPENAI_COMPATIBLE_API_KEY"] = kval
            if custom_url.startswith("http://"):
                env["FREEFALL_ALLOW_CLEARTEXT_BASE_URL"] = "1"
        if self.drive_consent:
            env["FREEFALL_DRIVE_ALLOWED"] = "1"
        decider = "local"
        cmd = [
            sys.executable,
            "-m",
            "freefall",
            "serve",
            "--host",
            host,
            "--port",
            str(port),
            "--provider",
            spec,
            "--decider",
            decider,
        ]
        if self.speech_model:
            cmd.extend(["--stt", self.speech_model])
        log_path = DATA_DIR / "brain.log"
        try:
            log_file = open(log_path, "w", encoding="utf-8")
            self._brain_proc = subprocess.Popen(cmd, env=env, stdout=log_file, stderr=subprocess.STDOUT)
            for _ in range(120):
                if self._brain_proc.poll() is not None:
                    break
                if self._port_open(host, port):
                    return
                time.sleep(0.1)
            if self._brain_proc.poll() is not None:
                err_txt = log_path.read_text("utf-8", errors="ignore").strip().splitlines()
                self.brain_note = err_txt[-1] if err_txt else "Brain exited on startup."
        except Exception as e:
            self.brain_note = f"Could not start brain: {e}"

    def fetch_models(self, provider_name: str, base_url: str, api_key: str | None = None) -> None:
        p = provider_named(provider_name)
        url = (base_url.strip() or p.default_base_url).rstrip("/")
        if not url:
            self.fetch_status = "error"
            self.fetch_error = "Enter a base URL first."
            self.modelsFetched.emit()
            return
        self.set_base_url(p.name, url)
        if p.key_account and api_key and api_key.strip():
            self.save_key(p.key_account, api_key.strip())
        self.fetch_status = "fetching"
        self.fetch_error = None
        self.modelsFetched.emit()

        def _fetch() -> None:
            import httpx

            key = (api_key or "").strip() or (self.get_key(p.key_account) if p.key_account else "") or ""
            headers: dict[str, str] = {"Accept": "application/json"}
            if p.name == "Anthropic" and key:
                headers["x-api-key"] = key
                headers["anthropic-version"] = "2023-06-01"
            elif key:
                headers["Authorization"] = f"Bearer {key}"
            models: list[str] = []
            try:
                models_url = url if url.endswith("/models") else f"{url}/models"
                with httpx.Client(timeout=12.0, follow_redirects=False) as client:
                    resp = client.get(models_url, headers=headers)
                    if resp.status_code == 200:
                        payload = resp.json()
                        if isinstance(payload, dict) and isinstance(payload.get("data"), list):
                            for m in payload["data"]:
                                if not isinstance(m, dict) or not m.get("id"):
                                    continue
                                arch = m.get("architecture") or {}
                                out_mods = arch.get("output_modalities") if isinstance(arch, dict) else None
                                if isinstance(out_mods, list) and "text" not in out_mods:
                                    continue
                                models.append(str(m["id"]))
                        elif isinstance(payload, dict) and isinstance(payload.get("models"), list):
                            models = [
                                str(m.get("name") or m.get("id")) for m in payload["models"] if isinstance(m, dict)
                            ]
                        elif isinstance(payload, list):
                            models = [str(m["id"] if isinstance(m, dict) else m) for m in payload]
                    elif url.endswith("/v1") or "11434" in url:
                        tags_url = url[:-3] + "/api/tags" if url.endswith("/v1") else f"{url}/api/tags"
                        r2 = client.get(tags_url, headers=headers)
                        if r2.status_code == 200:
                            p2 = r2.json()
                            models = [
                                str(m["name"]) for m in p2.get("models", []) if isinstance(m, dict) and m.get("name")
                            ]
                    if not models and resp.status_code >= 400:
                        raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:160]}")
                models = sorted(dict.fromkeys(models))
                if not models:
                    raise RuntimeError("No models returned by endpoint.")
                self.fetched_models = models
                if not self.model or self.model not in models:
                    self.model = models[0]
                    self.save_settings()
                self.fetch_status = "ok"
                self.fetch_error = None
            except Exception as e:
                self.fetch_status = "error"
                self.fetch_error = str(e)
            self.modelsFetched.emit()

        threading.Thread(target=_fetch, daemon=True).start()

    def stop_brain(self) -> None:
        if self._brain_proc is not None:
            try:
                self._brain_proc.terminate()
                self._brain_proc.wait(timeout=2)
            except Exception:
                try:
                    self._brain_proc.kill()
                except Exception:
                    pass
            self._brain_proc = None

    def restart_brain(self) -> None:
        self.disconnect()
        self.stop_brain()
        self.connect()

    def connect(self) -> None:
        if not self.disclosure_accepted:
            return
        if self._ws_thread is not None and self._ws_thread.is_alive():
            return
        self.status = "connecting"
        self.brain_note = None
        self.changed.emit()

        self._stop_ws.clear()

        def _runner() -> None:
            self.ensure_brain_running()
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._ws_loop = loop
            try:
                if not self._stop_ws.is_set():
                    loop.run_until_complete(self._ws_main())
            except Exception as e:
                self.status = "unreachable"
                self.brain_note = str(e)
                self.changed.emit()
            finally:
                loop.close()
                self._ws_loop = None

        self._ws_thread = threading.Thread(target=_runner, daemon=True)
        self._ws_thread.start()

    def disconnect(self) -> None:
        self.buddy.reset_progress()
        self._connect_generation += 1
        self._stop_ws.set()
        if self._ws_loop and self._ws_conn:
            try:
                asyncio.run_coroutine_threadsafe(self._ws_conn.close(), self._ws_loop)
            except Exception:
                pass
        self.status = "off"
        self.changed.emit()

    def reconnect(self) -> None:
        self.disconnect()
        generation = self._connect_generation

        def resume():
            if generation != self._connect_generation:
                return
            if self._ws_thread and self._ws_thread.is_alive():
                QTimer.singleShot(120, resume)
            elif self._stop_ws.is_set():
                self.connect()

        QTimer.singleShot(150, resume)

    async def _ws_main(self) -> None:
        import websockets

        target = None
        try:
            if self.single_window:
                if not self.private_app:
                    self.status = "off"
                    self.changed.emit()
                    return
                from .background import Target

                target = Target(self.private_app)
            self._target = target
            async with websockets.connect(self.brain_url, max_size=8 << 20) as ws:
                if self._stop_ws.is_set():
                    return
                self._ws_conn = ws
                screen_w, screen_h = self._get_screen_size()
                self._latest_display_size = (screen_w, screen_h)
                create_evt = {
                    "type": "session.create",
                    "id": f"evt_{uuid.uuid4().hex[:20]}",
                    "ts": time.time(),
                    "data": {
                        "client": "freefall-linux-app/0.2",
                        "platform": "linux",
                        "displays": [
                            {
                                "id": 1,
                                "width_pt": float(screen_w),
                                "height_pt": float(screen_h),
                                "scale": 1.0,
                                "origin": [0.0, 0.0],
                            }
                        ],
                        "modes": ["dry-run"] if self.mode == "dry-run" else ["dry-run", self.mode],
                        "mode": self.mode,
                        "drive_consent": bool(self.drive_consent),
                        "input_backend": "x11",
                        "target_app": target.label if target else None,
                        "capture": "app" if target else "screen",
                        "confirmations": self.confirm_risky,
                        "capabilities": ["draw", "draw.visible"],
                    },
                }
                await ws.send(json.dumps(create_evt))

                self._frame_seq = 0
                self._first_frame_sent = False
                frame_task = asyncio.create_task(self._frame_loop(ws))
                try:
                    async for raw in ws:
                        if self._stop_ws.is_set():
                            break
                        if isinstance(raw, str):
                            try:
                                await self._handle_event(ws, json.loads(raw))
                            except Exception as ev_err:
                                self.brain_note = f"Event error: {ev_err}"
                                self.changed.emit()
                finally:
                    frame_task.cancel()
                    await asyncio.gather(frame_task, return_exceptions=True)
        except Exception as e:
            if not self._stop_ws.is_set():
                self.status = "unreachable"
                self.brain_note = str(e)
                self.changed.emit()
        finally:
            if target:
                target.d.close()
            self._target = None
            self._ws_conn = None
            self._first_frame_sent = False
            self._turn_pending = False

    @staticmethod
    def _get_screen_size() -> tuple[int, int]:
        app = QApplication.instance()
        if app and app.primaryScreen():
            g = app.primaryScreen().size()
            return (g.width(), g.height())
        return (1920, 1080)

    async def _send_pending_asks(self, ws: Any) -> None:
        if not self._first_frame_sent or self.status != "connected" or self._turn_pending or self.current is not None:
            return
        if self._pending_asks:
            q = self._pending_asks.pop(0)
            self._turn_pending = True
            px, py = get_pointer_pos()
            evt = {
                "type": "input.text.append",
                "id": f"evt_{uuid.uuid4().hex[:20]}",
                "session": self.session_id,
                "ts": time.time(),
                "data": {"text": q, "pointer": [px, py]},
            }
            await ws.send(json.dumps(evt))

    async def _frame_loop(self, ws: Any) -> None:
        header_struct = struct.Struct(">BdI")
        with mss.MSS() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            while not self._stop_ws.is_set():
                try:
                    cap_t = time.monotonic()
                    target = self._target
                    if self.single_window != bool(target) or (target and target.label != self.private_app):
                        return
                    if target:
                        pil = target.image(self._latest_display_size)
                    else:
                        img = sct.grab(mon)
                        pil = Image.frombytes("RGB", img.size, img.bgra, "raw", "BGRX")
                    max_w = 1280
                    if pil.width > max_w:
                        nh = int(pil.height * max_w / pil.width)
                        pil = pil.resize((max_w, nh), Image.Resampling.BILINEAR)
                    self._latest_shot_size = (pil.width, pil.height)
                    buf = io.BytesIO()
                    pil.save(buf, format="JPEG", quality=75)
                    jpeg = buf.getvalue()
                    self._frame_seq += 1
                    seq = self._frame_seq
                    ts = time.monotonic()
                    if self._stop_ws.is_set() or self.single_window != bool(target):
                        return
                    await ws.send(header_struct.pack(1, ts, seq) + jpeg)
                    meta = {
                        "type": "media.frame.meta",
                        "id": f"evt_{uuid.uuid4().hex[:20]}",
                        "session": self.session_id,
                        "ts": ts,
                        "data": {
                            "seq": seq,
                            "display": 1,
                            "scale": 1.0,
                            "captured": min(cap_t, ts),
                        },
                    }
                    await ws.send(json.dumps(meta))
                    if target and self.mode == "background":
                        payload = target.update(seq, pil.size, self._latest_display_size)
                        if payload is not None:
                            await ws.send(
                                json.dumps(
                                    dict(
                                        type="ax.elements",
                                        session=self.session_id,
                                        id=uuid.uuid4().hex,
                                        ts=time.time(),
                                        data=payload,
                                    )
                                )
                            )
                            self.brain_note = (
                                None if payload["elements"] else "No accessible controls. Try another window."
                            )
                            self.changed.emit()
                    self._first_frame_sent = True
                    await self._send_pending_asks(ws)
                except Exception:
                    if self._target or self.single_window:
                        self._first_frame_sent = False
                        self.status = "unreachable"
                        self.brain_note = "Window unavailable. Select a visible window again."
                        self.changed.emit()
                        await ws.close()
                        return
                await asyncio.sleep(0.5)

    async def _handle_event(self, ws: Any, msg: dict[str, Any]) -> None:
        typ = msg.get("type", "")
        data = msg.get("data") or {}
        if typ == "session.created":
            self.session_id = data.get("session_id") or data.get("session") or msg.get("session")
            self.status = "connected"
            self.brain_note = None
            await self._send_pending_asks(ws)
            self.changed.emit()
        elif typ == "computer.label.updated":
            lbl = data.get("label", "Idle")
            if lbl == "Listening" and not self.listening:
                lbl = "Idle"
            detail = data.get("detail")
            self.buddy.set_label(lbl, detail)
            self.changed.emit()
        elif typ == "say":
            txt = data.get("text", "")
            if txt:
                self._said_in_current_task = True
                txt = self._report(txt)
                self.answer = txt
                self.answer_is_problem = False
                self.buddy.say(txt)
                if self.voice_on:
                    self.speak_text(txt)
                self.changed.emit()
        elif typ == "live.transcript":
            txt = data.get("text", "")
            if txt:
                self.buddy.transcript(txt)
                self.changed.emit()
        elif typ == "confirm.request":
            cid = str(data.get("confirm_id") or data.get("id") or "")
            summary = str(data.get("summary", "Confirm action"))
            if not self.confirm_risky:
                self._send_confirm_reply(cid, True)
            else:
                cd = float(data.get("countdown", self.countdown))
                self.buddy.request_confirm(cid, summary, min(cd, float(self.countdown)))
            self.changed.emit()
        elif typ == "computer.safety.started":
            tgt = data.get("target")
            if isinstance(tgt, dict) and "x" in tgt and "y" in tgt:
                gx, gy = self._map_point(float(tgt["x"]), float(tgt["y"]))
                self.buddy.preview((gx, gy))
        elif typ == "computer.safety.finished":
            if data.get("outcome") != "allow":
                self.buddy.cancel_preview()
        elif typ == "task.updated":
            t_state = data.get("state")
            if t_state == "active" and self.buddy.progress_task != data.get("task_id", ""):
                self._action_error = ""
                self._preview_only = False
                self.buddy.reset_progress(data.get("task_id", ""))
                self._said_in_current_task = False
            if t_state == "active" and self._awaiting_voice_transcript:
                self._awaiting_voice_transcript = False
                heard = str(data.get("title", "")).strip()
                if heard:
                    self.last_transcript = heard
                    self.buddy.transcript(heard)
            self._apply_task_update(data)
            if t_state in ("done", "stopped", "failed", "cancelled"):
                self.buddy.progress_task = None
                if t_state != "done":
                    self.buddy.command_until = 0
                if not self.buddy.confirm:
                    preview = self._preview_only or self.mode == "dry-run"
                    good = t_state == "done" and not self._action_error
                    self.buddy.set(
                        BuddyState.DONE if good else BuddyState.ERROR,
                        ("Preview only" if preview else "Finished")
                        if good
                        else ("Action failed" if self._action_error else t_state.capitalize()),
                    )
                if not self._said_in_current_task:
                    notes = data.get("notes") or []
                    fallback_txt = str(notes[0]).strip() if notes else ""
                    if fallback_txt or self._action_error or self._preview_only:
                        fallback_txt = self._report(fallback_txt)
                        self._said_in_current_task = True
                        self.answer = fallback_txt
                        self.answer_is_problem = t_state == "stopped"
                        self.buddy.say(fallback_txt)
                        if self.voice_on and t_state == "done":
                            self.speak_text(fallback_txt)
                        self.changed.emit()
                self._turn_pending = False
                if self._pending_asks:
                    await self._send_pending_asks(ws)
        elif typ == "clock.report":
            self._apply_clock_report(data)
        elif typ == "ink.draw":
            self._apply_ink_draw(data)
        elif typ == "computer.commands":
            cmds = data.get("cmds") or data.get("commands") or []
            results = []
            for cmd in cmds:
                verb = (cmd.get("line") or cmd.get("verb") or "").partition(" ")[0].lower()
                counted = verb not in {"", "wait", "answer", "reply", "respond", "say", "think"}
                if counted:
                    self.buddy.record_action(cmd.get("mode", self.mode))
                if counted and verb != "done" and cmd.get("mode", self.mode) == "dry-run":
                    self._preview_only = True
                try:
                    res = await self._execute_command_async(cmd)
                except Exception:
                    res = dict(cmd_id=cmd.get("cmd_id", ""), ok=False, error="Desktop action failed")
                if not res.get("ok"):
                    self._action_error = res.get("error") or "Desktop action failed"
                    self.answer = self._action_error
                    self.answer_is_problem = True
                    self.changed.emit()
                if counted and not res.get("ok"):
                    self.buddy.command_until = 0
                    self.buddy.show_error("Command failed")
                results.append(res)
            ack = {
                "type": "computer.command.results",
                "id": f"evt_{uuid.uuid4().hex[:20]}",
                "session": self.session_id,
                "ts": time.time(),
                "data": {"results": results},
            }
            await ws.send(json.dumps(ack))
        elif typ == "error":
            self._turn_pending = False
            msg_txt = data.get("message") or str(data)
            self.answer = msg_txt
            self.answer_is_problem = True
            self.buddy.show_error(msg_txt)
            self.changed.emit()

    def _report(self, text):
        import re

        if self._action_error:
            return self._action_error
        delivery = re.search(r"(?i)\b(sent|delivered|submitted|posted)\b|भेज दिया|भेज दी", text)
        if self._preview_only or (
            self.mode == "dry-run"
            and (delivery or re.search(r"(?i)\b(opened|clicked|typed|launched|saved|deleted)\b|खोल दिया", text))
        ):
            return "Preview only. Nothing was clicked, typed or sent. Select Drive for real actions."
        if delivery:
            return "Delivery is unverified. Check the destination before retrying."
        return text

    def _map_point(self, x: float, y: float) -> tuple[float, float]:
        sw, sh = self._latest_shot_size
        dw, dh = self._latest_display_size
        return (x * dw / max(1, sw), y * dh / max(1, sh))

    async def _execute_command_async(self, cmd: dict[str, Any]) -> dict[str, Any]:
        line = cmd.get("line", "")
        if line.strip().lower().startswith("wait "):
            try:
                ms = float(line.strip().split()[1])
                await asyncio.sleep(min(10.0, max(0.0, ms / 1000.0)))
                return {"cmd_id": cmd.get("cmd_id", ""), "ok": True, "via": cmd.get("mode", self.mode)}
            except Exception:
                pass
        return self._execute_command(cmd)

    def _execute_command(self, cmd: dict[str, Any]) -> dict[str, Any]:
        from freefall.commands import describe_command, parse_line

        cid = cmd.get("cmd_id", "")
        line = cmd.get("line", "")
        mode = cmd.get("mode", self.mode)

        parsed = None
        try:
            parsed = parse_line(line, elements=self._target.table if self._target else None)
        except Exception:
            pass

        if parsed is None or not hasattr(parsed, "verb"):
            return {"cmd_id": cid, "ok": False, "via": mode, "error": "Invalid or stale command"}
        verb = (parsed.verb if parsed else (cmd.get("verb") or (line.split()[0] if line else ""))).lower()
        args = dict(parsed.args) if parsed else dict(cmd.get("args") or {})
        desc = describe_command(parsed) if parsed else line

        # Map coordinates to display points and fly buddy
        gx, gy = None, None
        tgt = cmd.get("target")
        if isinstance(tgt, dict) and "x" in tgt and "y" in tgt:
            gx, gy = self._map_point(float(tgt["x"]), float(tgt["y"]))
        elif "x" in args and "y" in args:
            gx, gy = self._map_point(float(args["x"]), float(args["y"]))
        elif "x1" in args and "y1" in args:
            gx, gy = self._map_point(float(args["x1"]), float(args["y1"]))

        if gx is not None and gy is not None:
            if verb == "point":
                self.buddy.point((gx, gy))
            else:
                self.buddy.fly((gx, gy))

        ok = True
        err: str | None = None

        if verb == "wait":
            ms = float(args.get("ms", 300))
            time.sleep(min(10.0, max(0.0, ms / 1000.0)))
        elif verb in ("answer", "reply", "respond"):
            ans_txt = (
                str(args.get("text") or (line.split(" ", 1)[1] if " " in line else "")).strip().strip('"').strip("'")
            )
            if ans_txt:
                self._said_in_current_task = True
                ans_txt = self._report(ans_txt)
                self.answer = ans_txt
                self.answer_is_problem = False
                self.buddy.say(ans_txt)
                if self.voice_on:
                    self.speak_text(ans_txt)
                self.changed.emit()
        elif verb in ("done", "say", "point", "point_at", "inspect", "el_point", "think"):
            pass
        elif mode in ("dry-run", "guide"):
            mode = "preview"
        elif mode != self.mode and mode not in ("guide", "dry-run"):
            ok, err = False, "Mode changed. Retry the task."
        elif mode == "background" and verb not in ("point", "point_at", "el_point", "inspect"):
            try:
                if self._stop_ws.is_set() or not self._target or self._target.label != self.private_app:
                    raise ValueError("Select the target window first.")
                mode = self._target.act(cmd, verb, args)
            except Exception as exc:
                ok, err = False, str(exc) if isinstance(exc, ValueError) else "Background action unavailable"
                self.brain_note = err
                self.changed.emit()
        elif mode == "drive" and self._stop_ws.is_set():
            ok, err = False, "Disconnected"
        elif mode == "drive" and self.single_window:
            ok, err = False, "Use Background for one window or select Whole screen for Drive."
        elif verb == "open" and mode == "drive" and self.drive_consent:
            target_str = str(args.get("text") or args.get("target") or args.get("app") or args.get("url") or "")
            if not target_str and line.lower().startswith("open "):
                target_str = line[5:].strip()
            ok = open_app_or_url(target_str)
            if not ok:
                err = f"could not open {target_str}"
        elif mode == "drive" and self.drive_consent:
            if (
                verb in ("click", "double", "double_click", "triple_click", "right_click", "middle_click")
                and gx is not None
                and gy is not None
            ):
                btn = {"right": 3, "middle": 2}.get(args.get("button"), 1)
                cnt = 2 if verb == "double" else int(args.get("count", 1))
                ok = send_click(int(gx), int(gy), button=btn, count=cnt)
            elif verb == "move" and gx is not None and gy is not None:
                ok = send_move(int(gx), int(gy))
            elif verb == "drag" and gx is not None and gy is not None and "x2" in args and "y2" in args:
                gx2, gy2 = self._map_point(float(args["x2"]), float(args["y2"]))
                ok = send_drag(int(gx), int(gy), int(gx2), int(gy2))
            elif verb == "mouse_down":
                ok = send_mouse_down(int(gx) if gx is not None else None, int(gy) if gy is not None else None)
            elif verb == "mouse_up":
                ok = send_mouse_up(int(gx) if gx is not None else None, int(gy) if gy is not None else None)
            elif verb == "type":
                ok = send_type(str(args.get("text", "")))
            elif verb in ("press", "key"):
                ok = send_key("+".join(args.get("keys") or [args.get("key", "")]))
            elif verb == "key_down":
                ok = send_key_down(str(args.get("key", "")))
            elif verb == "key_up":
                ok = send_key_up(str(args.get("key", "")))
            elif verb == "scroll":
                ok = send_scroll(
                    int(args.get("dx", 0)),
                    int(args.get("dy", 0)),
                    int(gx) if gx is not None else None,
                    int(gy) if gy is not None else None,
                )
            else:
                ok, err = False, "Unsupported desktop action"
        else:
            ok, err = False, "Drive permission required"
        if not ok and not err:
            err = f"{verb} failed. Check the active window."
        # Record active step
        active = self.current
        if active is not None:
            active.steps.append(
                Step(
                    id=cid,
                    line=line,
                    text=desc,
                    status=("preview" if mode == "preview" else "done") if ok else "failed",
                    ok=ok,
                    via=mode,
                )
            )
            self.save_history()
            self.changed.emit()

        res: dict[str, Any] = {"cmd_id": cid, "ok": ok, "via": mode}
        if err:
            res["error"] = err
        return res

    def _apply_task_update(self, data: dict[str, Any]) -> None:
        tid = str(data.get("task_id", ""))
        key = f"{self.session_id or ''}/{tid}"
        state = data.get("state", "active")
        title = data.get("title", "Task")
        notes = data.get("notes")
        for t in self.tasks:
            if t.run == key:
                t.state = state
                t.title = title
                if notes is not None:
                    t.notes = list(notes)
                if state in ("done", "stopped") and t.ended is None:
                    t.ended = time.time()
                break
        else:
            rec = TaskRecord(
                id=str(uuid.uuid4()),
                run=key,
                title=title,
                state=state,
                started=time.time(),
                ended=time.time() if state in ("done", "stopped") else None,
                mode=self.mode,
                notes=list(notes) if notes else [],
            )
            self.tasks.insert(0, rec)
        self.tasks = self.tasks[:200]
        self.save_history()
        self.changed.emit()

    def _apply_clock_report(self, data: dict[str, Any]) -> None:
        cid = str(data.get("cmd_id", ""))
        for t in self.tasks:
            for s in t.steps:
                if s.id == cid:
                    s.see = data.get("obs", data.get("see_ms"))
                    s.send = data.get("net", data.get("send_ms"))
                    inf = data.get("inf")
                    line = data.get("line")
                    if inf is not None or line is not None:
                        s.think = (inf or 0.0) + (line or 0.0)
                    else:
                        s.think = data.get("think_ms")
                    s.act = data.get("disp", data.get("act_ms"))
                    s.app = data.get("app", data.get("app_ms"))
                    s.check = data.get("fb", data.get("check_ms"))
                    s.waited_ms = data.get("waited_ms")
                    self.save_history()
                    self.changed.emit()
                    return

    def _apply_ink_draw(self, data: dict[str, Any]) -> None:
        if not self.drawing_on:
            return
        shape = data.get("shape", "box")
        if shape == "clear":
            self.drawing.clear()
            return
        if shape == "erase" and data.get("id"):
            self.drawing.erase_name(str(data["id"]))
            return
        nums = data.get("nums") or []
        rect = QRectF(0, 0, 0, 0)
        pts: list[tuple[float, float]] = []
        anchor = (0.0, 0.0)
        if shape in ("box", "highlight", "ellipse") and len(nums) >= 4:
            x0, y0 = self._map_point(nums[0], nums[1])
            x1, y1 = self._map_point(nums[0] + nums[2], nums[1] + nums[3])
            rect = QRectF(x0, y0, x1 - x0, y1 - y0)
        elif shape == "circle" and len(nums) >= 3:
            cx, cy = self._map_point(nums[0], nums[1])
            rx, _ = self._map_point(nums[2], 0)
            rect = QRectF(cx - rx, cy - rx, 2 * rx, 2 * rx)
        elif shape in ("line", "arrow") and len(nums) >= 4:
            a = self._map_point(nums[0], nums[1])
            b = self._map_point(nums[2], nums[3])
            pts = [a, b]
            anchor = a
        elif len(nums) >= 2:
            anchor = self._map_point(nums[0], nums[1])
            rect = QRectF(anchor[0] - 13, anchor[1] - 13, 26, 26)
        self.drawing.add(
            DrawItem(
                id=str(uuid.uuid4()),
                shape=shape,
                rect=rect,
                points=pts,
                anchor=anchor,
                text=data.get("text"),
                step=data.get("step"),
                name=data.get("id"),
                color_str=data.get("color"),
                keep=bool(data.get("keep", False)),
            )
        )

    # MARK: Actions

    def ask(self, text: str) -> None:
        if self.single_window and not self.private_app:
            self.brain_note = "Select an open window first."
            self.changed.emit()
            return
        q = text.strip()
        if not q:
            return
        self.draft = ""
        if not self.current:
            self.buddy.reset_progress()
        self.answer_is_problem = False
        self.buddy.set(BuddyState.THINKING, "Thinking")
        if self.status != "connected":
            self._pending_asks.append(q)
            self.connect()
            self.changed.emit()
            return
        if self._ws_conn and self._ws_loop:
            if not self._first_frame_sent or self._turn_pending or self.current is not None:
                self._pending_asks.append(q)
            else:
                self._turn_pending = True
                px, py = get_pointer_pos()
                evt = {
                    "type": "input.text.append",
                    "id": f"evt_{uuid.uuid4().hex[:20]}",
                    "session": self.session_id,
                    "ts": time.time(),
                    "data": {"text": q, "pointer": [px, py]},
                }
                asyncio.run_coroutine_threadsafe(self._ws_conn.send(json.dumps(evt)), self._ws_loop)
        self.changed.emit()

    def stop(self) -> None:
        self.buddy.reset_progress()
        self.listening = False
        self._turn_pending = False
        self._pending_asks.clear()
        self.buddy.set(BuddyState.IDLE, "")
        self.drawing.clear()
        if self._ws_conn and self._ws_loop:
            evt = {
                "type": "computer.input.nack",
                "id": f"evt_{uuid.uuid4().hex[:20]}",
                "session": self.session_id,
                "ts": time.time(),
                "data": {"scope": "escape"},
            }
            asyncio.run_coroutine_threadsafe(self._ws_conn.send(json.dumps(evt)), self._ws_loop)
        for t in self.tasks:
            if t.state == "active":
                t.state = "stopped"
                t.ended = time.time()
        self.save_history()
        self.changed.emit()

    def _send_confirm_reply(self, cid: str, approved: bool) -> None:
        if self._ws_conn and self._ws_loop:
            evt = {
                "type": "confirm.reply",
                "id": f"evt_{uuid.uuid4().hex[:20]}",
                "session": self.session_id,
                "ts": time.time(),
                "data": {"confirm_id": cid, "approved": approved},
            }
            asyncio.run_coroutine_threadsafe(self._ws_conn.send(json.dumps(evt)), self._ws_loop)

    @staticmethod
    def detect_clean_mic_source() -> str | None:
        """Prefer echo-cancelled / Clear_Voice PipeWire source over raw mic."""
        if not shutil.which("pactl"):
            return None
        try:
            out = subprocess.check_output(
                ["pactl", "list", "sources", "short"], text=True, stderr=subprocess.DEVNULL, timeout=2
            )
            for line in out.splitlines():
                parts = line.split()
                if len(parts) < 2:
                    continue
                name = parts[1]
                if name.endswith(".monitor"):
                    continue
                low = name.lower()
                if "clear_voice" in low or "echo" in low or "cancel" in low:
                    return name
        except Exception:
            pass
        return None

    def start_listening(self) -> None:
        if self.listening:
            return
        if self.status != "connected":
            self.connect()
        self.buddy.reset_progress()
        self.listening = True
        self.buddy.set(BuddyState.LISTENING, "Listening")
        self.changed.emit()

        import numpy as np

        header_struct = struct.Struct(">BdI")
        src = self.detect_clean_mic_source()
        if shutil.which("parec"):
            cmd = ["parec", "--rate=24000", "--channels=1", "--format=s16le", "--latency-msec=40"]
            if src:
                cmd.extend(["-d", src])
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self._mic_proc = proc

                def _pump() -> None:
                    assert proc.stdout is not None
                    while self.listening and proc.poll() is None:
                        chunk = proc.stdout.read(2400)
                        if not chunk:
                            break
                        samples = np.frombuffer(chunk, dtype=np.int16)
                        rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) if len(samples) else 0.0
                        self.buddy.set_mic_level(min(1.0, rms / 2500.0))
                        if self._ws_conn and self._ws_loop and self.status == "connected":
                            self._audio_seq += 1
                            pkt = header_struct.pack(2, time.monotonic(), self._audio_seq) + chunk
                            asyncio.run_coroutine_threadsafe(self._ws_conn.send(pkt), self._ws_loop)

                threading.Thread(target=_pump, daemon=True).start()
                return
            except Exception:
                self._mic_proc = None

        try:
            import sounddevice as sd

            def _cb(indata, frames, _time_info, _status) -> None:
                if not self.listening:
                    return
                samples = indata[:, 0] if indata.ndim > 1 else indata
                rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2))) if len(samples) else 0.0
                self.buddy.set_mic_level(min(1.0, rms / 2500.0))
                if self._ws_conn and self._ws_loop and self.status == "connected":
                    self._audio_seq += 1
                    pkt = header_struct.pack(2, time.monotonic(), self._audio_seq) + samples.tobytes()
                    asyncio.run_coroutine_threadsafe(self._ws_conn.send(pkt), self._ws_loop)

            self._mic_stream = sd.InputStream(samplerate=24000, channels=1, dtype="int16", blocksize=1200, callback=_cb)
            self._mic_stream.start()
        except Exception as e:
            self.listening = False
            self.buddy.show_error(f"Mic unavailable: {e}")
            self.changed.emit()

    def stop_listening(self) -> None:
        if not self.listening:
            return
        self.listening = False
        self.buddy.set_mic_level(0.0)
        mic_proc = getattr(self, "_mic_proc", None)
        if mic_proc is not None:
            try:
                mic_proc.terminate()
                mic_proc.wait(timeout=1)
            except Exception:
                pass
            self._mic_proc = None
        if self._mic_stream is not None:
            try:
                self._mic_stream.stop()
                self._mic_stream.close()
            except Exception:
                pass
            self._mic_stream = None
        if self._ws_conn and self._ws_loop and self.status == "connected":
            if self._turn_pending or self.current is not None:
                # Cancel any stuck previous task so the new voice request never hits busy
                nack = {
                    "type": "computer.input.nack",
                    "id": f"evt_{uuid.uuid4().hex[:20]}",
                    "session": self.session_id,
                    "ts": time.time(),
                    "data": {"scope": "escape"},
                }
                asyncio.run_coroutine_threadsafe(self._ws_conn.send(json.dumps(nack)), self._ws_loop)
                self._turn_pending = False
            px, py = get_pointer_pos()
            evt = {
                "type": "input.audio.end",
                "id": f"evt_{uuid.uuid4().hex[:20]}",
                "session": self.session_id,
                "ts": time.time(),
                "data": {"pointer": [px, py]},
            }
            asyncio.run_coroutine_threadsafe(self._ws_conn.send(json.dumps(evt)), self._ws_loop)
            self._awaiting_voice_transcript = True
            self.buddy.set(BuddyState.THINKING, "Thinking")
        else:
            self.buddy.set(BuddyState.IDLE, "")
        self.changed.emit()

    def copy_answer(self) -> None:
        if not self.answer:
            return
        cb = QApplication.clipboard()
        if cb:
            cb.setText(self.answer.strip())
            self.answer_note = "Copied"
            self.changed.emit()

    def insert_answer(self) -> None:
        if not self.answer or self.answer_is_problem:
            return
        if self.mode == "drive" and self.drive_consent and not self.single_window:
            self.answer_note = "Input sent" if send_type(self.answer.strip()) else "Typing failed"
        else:
            self.copy_answer()
            self.answer_note = "Copied (switch to Drive to type)"
        self.changed.emit()

    def speak_text(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        choice = self.tts_model or "edge:brian"

        def _say() -> None:
            tmp_path: str | None = None
            try:
                import tempfile

                if choice == "kokoro:v1":
                    kokoro_dir = DATA_DIR / "tts" / "kokoro"
                    onnx_p = kokoro_dir / "kokoro-v1.0.onnx"
                    voices_p = kokoro_dir / "voices-v1.0.bin"
                    if onnx_p.exists() and voices_p.exists():
                        import wave
                        import numpy as np
                        from kokoro_onnx import Kokoro

                        if self._kokoro_engine is None:
                            self._kokoro_engine = Kokoro(str(onnx_p), str(voices_p))
                        has_dev = any("\u0900" <= ch <= "\u097f" for ch in clean)
                        voice = "hf_alpha" if has_dev else "am_adam"
                        lang = "hi" if has_dev else "en-us"
                        samples, sr = self._kokoro_engine.create(clean, voice=voice, speed=1.05, lang=lang)
                        pcm16 = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
                        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                            tmp_path = tf.name
                        with wave.open(tmp_path, "wb") as wf:
                            wf.setnchannels(1)
                            wf.setsampwidth(2)
                            wf.setframerate(sr)
                            wf.writeframes(pcm16.tobytes())
                        player = shutil.which("paplay") or shutil.which("aplay")
                        if player:
                            subprocess.run(
                                [player, tmp_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False
                            )
                            return

                if choice in ("edge:brian", "kokoro:v1"):
                    import socket
                    import aiohttp
                    import edge_tts

                    if not getattr(aiohttp.TCPConnector, "_freefall_ipv4_patched", False):
                        _orig_init = aiohttp.TCPConnector.__init__

                        def _ipv4_init(conn_self: Any, *args: Any, **kwargs: Any) -> None:
                            kwargs.setdefault("family", socket.AF_INET)
                            _orig_init(conn_self, *args, **kwargs)

                        aiohttp.TCPConnector.__init__ = _ipv4_init  # type: ignore[method-assign]
                        aiohttp.TCPConnector._freefall_ipv4_patched = True  # type: ignore[attr-defined]

                    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
                        tmp_path = tf.name

                    asyncio.run(
                        edge_tts.Communicate(
                            clean,
                            "en-US-BrianMultilingualNeural",
                            rate="+4%",
                            pitch="+0Hz",
                        ).save(tmp_path)
                    )

                    player = shutil.which("paplay") or shutil.which("mpg123") or shutil.which("gst-play-1.0")
                    if player:
                        cmd = [player, "--quiet", tmp_path] if player.endswith("gst-play-1.0") else [player, tmp_path]
                        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                        return
            except Exception:
                pass
            finally:
                if tmp_path:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass

            if shutil.which("spd-say"):
                subprocess.run(["spd-say", clean], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            elif shutil.which("espeak-ng"):
                subprocess.run(["espeak-ng", clean], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

        threading.Thread(target=_say, daemon=True).start()

    # MARK: Account & Speech Model checks

    def check_agent_accounts(self) -> None:
        self.agent_accounts = {"codex": "checking", "claude": "checking", "antigravity": "checking"}
        self.changed.emit()

        def _check() -> None:
            res: dict[str, str] = {}
            res["codex"] = "signed_in" if (Path.home() / ".codex" / "auth.json").exists() else "missing"
            res["claude"] = "signed_in" if (Path.home() / ".claude").exists() else "missing"
            res["antigravity"] = "signed_in" if (Path.home() / ".gemini" / "antigravity").exists() else "missing"
            self.agent_accounts = res
            self.changed.emit()

        threading.Thread(target=_check, daemon=True).start()

    def refresh_speech_models(self) -> None:
        def _check() -> None:
            try:
                out = subprocess.check_output(
                    [sys.executable, "-m", "freefall", "speech-model", "status"],
                    text=True,
                    stderr=subprocess.STDOUT,
                    timeout=10,
                )
                for line in out.splitlines():
                    parts = line.strip().split()
                    if len(parts) == 2 and parts[0] in self.speech_states:
                        self.speech_states[parts[0]] = parts[1]
            except Exception:
                for k in list(self.speech_states):
                    self.speech_states[k] = "missing"
            self.speechStatusChanged.emit()

        threading.Thread(target=_check, daemon=True).start()

    def cancel_speech_install(self) -> None:
        proc = self._speech_proc
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass
        if self.speech_working:
            self.speech_states[self.speech_working] = "missing"
            self.speech_progress.pop(self.speech_working, None)
        self.speech_working = None
        self._speech_proc = None
        self.speechStatusChanged.emit()

    def install_speech_model(self, model_id: str) -> None:
        if self.speech_working is not None:
            return
        self.speech_working = model_id
        self.speech_states[model_id] = "downloading"
        self.speech_progress[model_id] = 0.0
        self.speech_errors.pop(model_id, None)
        self.speechStatusChanged.emit()

        def _dl() -> None:
            try:
                proc = subprocess.Popen(
                    [sys.executable, "-m", "freefall", "speech-model", "install", model_id],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
                self._speech_proc = proc
                assert proc.stdout is not None
                for line in proc.stdout:
                    s = line.strip()
                    parts = s.split(" ", 1)
                    if parts[0] == "progress" and len(parts) == 2:
                        try:
                            self.speech_progress[model_id] = float(parts[1])
                            self.speechStatusChanged.emit()
                        except ValueError:
                            pass
                    elif parts[0] == "error" and len(parts) == 2:
                        self.speech_errors[model_id] = parts[1]
                rc = proc.wait()
                if self._speech_proc is None:
                    return  # cancelled
                self.speech_states[model_id] = "ready" if rc == 0 else "failed"
                if rc == 0:
                    self.speech_model = model_id
                    self.save_settings()
            except Exception as e:
                self.speech_errors[model_id] = str(e)
                self.speech_states[model_id] = "failed"
            finally:
                self._speech_proc = None
                self.speech_working = None
                self.speechStatusChanged.emit()

        threading.Thread(target=_dl, daemon=True).start()

    def refresh_tts_models(self) -> None:
        kokoro_dir = DATA_DIR / "tts" / "kokoro"
        onnx_ok = (kokoro_dir / "kokoro-v1.0.onnx").exists() and (
            kokoro_dir / "kokoro-v1.0.onnx"
        ).stat().st_size > 100_000_000
        voices_ok = (kokoro_dir / "voices-v1.0.bin").exists() and (
            kokoro_dir / "voices-v1.0.bin"
        ).stat().st_size > 10_000_000
        self.tts_states["edge:brian"] = "ready"
        self.tts_states["system"] = "ready"
        if self.tts_working != "kokoro:v1":
            self.tts_states["kokoro:v1"] = "ready" if (onnx_ok and voices_ok) else "missing"
        self.ttsStatusChanged.emit()

    def cancel_tts_install(self) -> None:
        self._tts_cancel_flag.set()
        if self.tts_working:
            self.tts_states[self.tts_working] = "missing"
            self.tts_progress.pop(self.tts_working, None)
        self.tts_working = None
        self.ttsStatusChanged.emit()

    def install_tts_model(self, model_id: str) -> None:
        if self.tts_working is not None or model_id != "kokoro:v1":
            return
        self.tts_working = model_id
        self._tts_cancel_flag.clear()
        self.tts_states[model_id] = "downloading"
        self.tts_progress[model_id] = 0.0
        self.tts_errors.pop(model_id, None)
        self.ttsStatusChanged.emit()

        def _dl() -> None:
            import httpx

            kokoro_dir = DATA_DIR / "tts" / "kokoro"
            kokoro_dir.mkdir(parents=True, exist_ok=True)
            files = [
                (
                    "voices-v1.0.bin",
                    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin",
                    28_000_000,
                ),
                (
                    "kokoro-v1.0.onnx",
                    "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.onnx",
                    325_000_000,
                ),
            ]
            total_est = sum(f[2] for f in files)
            done_bytes = 0
            try:
                with httpx.Client(timeout=60.0, follow_redirects=True) as client:
                    for fname, url, est in files:
                        dst = kokoro_dir / fname
                        part = kokoro_dir / f"{fname}.part"
                        if dst.exists() and dst.stat().st_size > est * 0.7:
                            done_bytes += dst.stat().st_size
                            self.tts_progress[model_id] = min(0.99, done_bytes / total_est)
                            self.ttsStatusChanged.emit()
                            continue
                        with client.stream("GET", url) as resp:
                            resp.raise_for_status()
                            last_emit = 0.0
                            with open(part, "wb") as fp:
                                for chunk in resp.iter_bytes(chunk_size=131072):
                                    if self._tts_cancel_flag.is_set():
                                        part.unlink(missing_ok=True)
                                        return
                                    fp.write(chunk)
                                    done_bytes += len(chunk)
                                    now = time.monotonic()
                                    if now - last_emit >= 0.15:
                                        last_emit = now
                                        self.tts_progress[model_id] = min(0.99, done_bytes / total_est)
                                        self.ttsStatusChanged.emit()
                        part.replace(dst)
                self.tts_progress[model_id] = 1.0
                self.tts_states[model_id] = "ready"
                self.tts_model = model_id
                self.save_settings()
            except Exception as e:
                self.tts_errors[model_id] = str(e)
                self.tts_states[model_id] = "failed"
            finally:
                self.tts_working = None
                self.ttsStatusChanged.emit()

        threading.Thread(target=_dl, daemon=True).start()
