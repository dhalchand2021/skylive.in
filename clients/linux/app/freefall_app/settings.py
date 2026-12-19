"""The app's settings and history files. Never a key: those go to the desktop
keyring (keys.py).
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from . import model


@dataclass(frozen=True)
class Provider:
    name: str
    vendor: str
    key: str | None
    model: str
    hint: str


# The Mac app's list (BrainLaunch.providers), without the ChatGPT plan, whose
# sign-in check the Linux app does not have. tests/test_linux_app.py compares them.
PROVIDERS = (
    Provider("OpenRouter", "openrouter", "OPENROUTER_API_KEY", "anthropic/claude-haiku-5.5", "openrouter.ai/keys"),
    Provider("OpenAI", "openai", "OPENAI_API_KEY", "gpt-6-luna", "platform.openai.com/api-keys"),
    Provider("Anthropic", "anthropic", "ANTHROPIC_API_KEY", "claude-haiku-5-5", "console.anthropic.com/settings/keys"),
    Provider("Gemini", "gemini", "GEMINI_API_KEY", "gemini-3.1-flash-lite", "aistudio.google.com/apikey"),
    Provider("DeepSeek", "deepseek", "DEEPSEEK_API_KEY", "deepseek-flash", "platform.deepseek.com/api_keys"),
    Provider("Local", "ollama", None, "qwen3-vl:4b-instruct", "Runs on this computer with Ollama, no key needed"),
    Provider("Demo", "fake", None, "demo", "A scripted model for a first look: no key, no network"),
)

# Speech-to-text by name: (spec for --stt, label, note). Off until the user
# picks one: a voice is never sent anywhere by default.
SPEECH = (
    ("off", "Off", "Type your requests."),
    (
        "parakeet:v3",
        "On this computer",
        "Run .venv/bin/freefall speech-model install parakeet:v3 once. Audio never leaves.",
    ),
    ("openai:gpt-4o-mini-transcribe", "OpenAI", "Your recording goes to OpenAI. Uses your OpenAI key."),
)

MODES = (
    ("dry-run", "Dry-run", "Shows what it would do. Nothing is clicked."),
    ("background", "Background", "Acts in the app you pick while you keep working. Your pointer stays put."),
    ("drive", "Drive", "Not on Linux yet: it needs safety checks that have not run on real desktops."),
    ("guide", "Guide", "Explains what to do. You do the clicking; it never acts."),
)


def speech_choices(env: Mapping[str, str]) -> list[tuple[str, str, str]]:
    """The AppImage's brain has no on-device speech runtime (the local-stt extra)."""
    return [s for s in SPEECH if "FREEFALL_APPRUN" not in env or not s[0].startswith("parakeet")]


def provider(name: str) -> Provider:
    return next((p for p in PROVIDERS if p.name == name), PROVIDERS[-1])


@dataclass
class Settings:
    provider: str = "Demo"
    model: str = ""
    mode: str = "dry-run"
    private: bool = False
    speech: str = "off"
    companion: bool = True
    shortcuts: bool = False
    onboarded: bool = False

    @property
    def spec(self) -> str:
        p = provider(self.provider)
        return f"{p.vendor}:{self.model.strip() or p.model}"

    @property
    def effective_mode(self) -> str:
        """The Demo model replays a script without looking, so it only plans."""
        if provider(self.provider).vendor == "fake" and self.mode != "guide":
            return "dry-run"
        return self.mode if self.mode in ("dry-run", "background", "guide") else "dry-run"

    @property
    def needs_app(self) -> bool:
        return self.private or self.effective_mode == "background"

    @property
    def speech_key(self) -> str | None:
        return "OPENAI_API_KEY" if self.speech.startswith("openai:") else None

    def key_names(self) -> list[str]:
        """The saved keys this brain gets: the model's, and the one speech needs."""
        return list(dict.fromkeys(n for n in (provider(self.provider).key, self.speech_key) if n))


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "freefall"


def data_dir() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "freefall"


def _read(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, value: object) -> None:
    """Whole or not at all, and readable only by the user."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=1)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def load() -> Settings:
    raw = _read(config_dir() / "app.json")
    out = Settings()
    for f in fields(Settings):
        value = raw.get(f.name) if isinstance(raw, dict) else None
        if type(value) is type(getattr(out, f.name)):
            setattr(out, f.name, value)
    return out


def save(settings: Settings) -> None:
    _write(config_dir() / "app.json", asdict(settings))


def load_history() -> list[model.Task]:
    return model.load(_read(data_dir() / "history.json"))


def save_history(tasks: list[model.Task]) -> None:
    _write(data_dir() / "history.json", model.dump(tasks))
