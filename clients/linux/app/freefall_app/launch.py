"""Which programs the app starts, with which arguments and environment. Pure:
process.py runs them.

In the AppImage, AppRun names itself in FREEFALL_APPRUN and runs both. From a
checkout, the .venv and the Cargo build are used.
"""

from __future__ import annotations

import secrets
import socket
from collections.abc import Mapping
from pathlib import Path

from .settings import Settings

ROOT = Path(__file__).resolve().parents[4]
APP_ID = "ai.freefall.app"
OWNER_VARS = ("FREEFALL_OWNER_TOKEN", "FREEFALL_OWNER_BRAIN")


def brain_command(env: Mapping[str, str], root: Path = ROOT) -> list[str]:
    if apprun := env.get("FREEFALL_APPRUN"):
        return [apprun, "brain"]
    return [str(root / ".venv/bin/python"), "-m", "freefall", "serve", "--host", "127.0.0.1"]


def client_command(env: Mapping[str, str], root: Path = ROOT) -> list[str]:
    if apprun := env.get("FREEFALL_APPRUN"):
        return [apprun, "client"]
    target = Path(env.get("CARGO_TARGET_DIR") or root / "clients/target")
    built = [p for p in (target / "release/freefall-linux", target / "debug/freefall-linux") if p.is_file()]
    return [str(max(built, key=lambda p: p.stat().st_mtime, default=target / "release/freefall-linux"))]


def missing(command: list[str]) -> str:
    """Why `command` cannot start, in words that say what to do."""
    if Path(command[0]).is_file():
        return ""
    return (
        f"{command[0]} is not there. From a checkout, run make venv and "
        "cargo build --release --manifest-path clients/Cargo.toml -p freefall-linux --features pipewire"
    )


def portal_app_id(env: Mapping[str, str]) -> str:
    """The id the app's shortcuts are registered under. The client's rule for its
    stop shortcut (monitor::app_id), so one FREEFALL_APP_ID covers all three."""
    return env.get("FREEFALL_APP_ID", "").strip() or APP_ID


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def brain_url(port: int) -> str:
    return f"ws://127.0.0.1:{port}/v1/session"


def brain_args(settings: Settings, port: int) -> list[str]:
    # A hosted safety check or speech service only when the user named it
    # (public #1250), as for the brain AppRun starts.
    return ["--port", str(port), "--provider", settings.spec, "--stt", settings.speech, "--only-named-hosted"]


def new_token() -> str:
    return secrets.token_hex(32)


def brain_env(env: Mapping[str, str], keys: Mapping[str, str], token: str) -> dict[str, str]:
    """The shell's environment, the keys saved in the app (this process only:
    never arguments, files or logs) and a fresh owner token."""
    out = {k: v for k, v in env.items() if k not in OWNER_VARS}
    given = {k: v for k, v in keys.items() if v}
    out.update(given)
    out["FREEFALL_OWNER_TOKEN"] = token
    out["FREEFALL_APP_KEYS"] = ",".join(sorted(given))
    out["FREEFALL_EXIT_WITH_APP"] = "1"  # the brain quits when its stdin closes
    out["PYTHONUNBUFFERED"] = "1"
    return out


def client_args(settings: Settings, url: str, app: tuple[str, int] | None) -> list[str]:
    args = ["ui", "--brain", url, "--mode", settings.effective_mode]
    if settings.needs_app:
        if app is None:
            raise ValueError("pick an app first")
        args += ["--private", f"pid:{app[1]}", "--app-name", app[0]]
    return args


def client_env(env: Mapping[str, str], url: str, token: str) -> dict[str, str]:
    """The client proves the token to the brain. It needs no model key."""
    out = {k: v for k, v in env.items() if not k.upper().endswith("_API_KEY")}
    return out | {"FREEFALL_OWNER_TOKEN": token, "FREEFALL_OWNER_BRAIN": url}
