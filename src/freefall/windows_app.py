"""Windows desktop entry point, preferences and worker request boundaries."""
from __future__ import annotations

import json
import math
import os
import re
import sys
from pathlib import Path
import tkinter as tk

from .config import CONFIG_PATHS, Config, load_config
from .windows_desktop_ui import CAPTURES, MODES, DesktopController

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")


def settings_path() -> Path:
    """Per-user UI preferences; API keys are never written here."""
    from .paths import user_config_path

    return user_config_path().with_name("desktop.json")


def model_profiles_path() -> Path:
    """Non-secret model profile data, kept separately from desktop choices."""
    return settings_path().with_name("desktop-models.json")


def test_model_connection(spec: str, *, timeout_s: float = 15.0) -> str:
    """Send a minimal streaming request using the same key resolution as a worker."""
    import asyncio
    from .providers import get_provider
    from .providers.base import Message
    from .windows_model_profiles import validate_profile

    _, spec = validate_profile("Connection test", spec)
    timeout_s = float(timeout_s)
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("Connection timeout must be a positive finite number")
    env = credential_environment(spec, "local")
    cfg = load_config()
    key_names = {name for names in cfg.key_envs.values() for name in names}
    previous = {name: os.environ.get(name) for name in key_names}
    try:
        for name in key_names:
            if name in env:
                os.environ[name] = env[name]
            else:
                os.environ.pop(name, None)
        provider = get_provider(spec, cfg)

        async def probe() -> None:
            # Some reasoning models spend more than eight tokens before their
            # first visible text delta. Keep the probe tiny, but allow a short
            # answer so a healthy stream is not mistaken for an empty reply.
            stream = provider.stream([Message("user", "Reply with OK.")], max_tokens=64)
            try:
                async with asyncio.timeout(timeout_s):
                    await anext(stream)
            except TimeoutError:
                raise RuntimeError(f"Connection timed out after {timeout_s:g} seconds.") from None
            except StopAsyncIteration:
                raise RuntimeError("Provider returned no response.") from None
            finally:
                close = getattr(stream, "aclose", None)
                if close is not None:
                    await close()

        asyncio.run(probe())
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    return f"Connection successful: {provider.name}"


def normalize_target(value: object) -> int | str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("Choose an app or enter its name.")
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
        if value.isdecimal():
            value = int(value)
    if isinstance(value, int) and value <= 0:
        raise ValueError("Choose a running app.")
    return value


def _clean_preferences(value: object) -> dict:
    if not isinstance(value, dict):
        return {}
    clean = {
        key: value[key].strip()
        for key in ("provider", "decider", "show_hotkey", "ptt_hotkey", "live_provider", "tts_voice")
        if isinstance(value.get(key), str) and value[key].strip()
    }
    for key in ("show_hotkey", "ptt_hotkey"):
        if key in clean:
            from .windows_shell import parse_hotkey

            try:
                clean[key] = parse_hotkey(clean[key]).label
            except ValueError:
                clean.pop(key)
    clean.update({key: value[key] for key in ("realtime", "speech", "confirmations") if type(value.get(key)) is bool})
    if value.get("mode") in MODES.values():
        clean["mode"] = value["mode"]
    if value.get("capture") in CAPTURES.values():
        clean["capture"] = value["capture"]
    if type(value.get("display")) is int and value["display"] > 0:
        clean["display"] = value["display"]
    if value.get("speech_voice") in {"system", "openai"}:
        clean["speech_voice"] = value["speech_voice"]
    if type(value.get("speech_rate")) in (int, float) and 0 <= value["speech_rate"] <= 1:
        clean["speech_rate"] = float(value["speech_rate"])
    if value.get("pointer_tolerance") in {"sensitive", "standard", "assistive"}:
        clean["pointer_tolerance"] = value["pointer_tolerance"]
    if "target" in value:
        try:
            clean["target"] = normalize_target(value["target"])
        except ValueError:
            pass
    return clean


def _saved_preferences() -> dict:
    try:
        value = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return _clean_preferences(value)


def save_preferences(provider: str, decider: str, **choices) -> Path:
    """Atomically save UI preferences while excluding API keys and consent."""
    provider, decider = provider.strip(), decider.strip()
    if not provider or not decider:
        raise ValueError("provider and decider cannot be empty")
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    contents = json.dumps(_clean_preferences({"provider": provider, "decider": decider, **choices}), indent=2) + "\n"
    try:
        temporary.write_text(contents, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def initial_preferences() -> tuple[str, str]:
    cfg = load_config()
    defaults = Config()
    provider = cfg.provider
    decider = cfg.decider

    # A clean install opens in the offline Demo instead of presenting an
    # unreachable cloud model. Existing config and environment selections win.
    configured = any(path.is_file() for path in CONFIG_PATHS) or "FREEFALL_PROVIDER" in os.environ
    if not configured and provider == defaults.provider and not cfg.api_key("openrouter"):
        provider = "fake:demo"
    if decider == defaults.decider and not cfg.api_key("openai"):
        decider = "local"

    saved = _saved_preferences()
    provider = saved.get("provider", provider)
    decider = saved.get("decider", decider)
    return provider, decider


def build_request(task: str, provider: str, decider: str, *, live: bool = False,
                  display: int = 1, voice: bool = False, mode: str | None = None,
                  capture: str = "screen", target: int | str | None = None,
                  drive_consent: bool | None = None, realtime: bool = False,
                  speech: bool = False, live_provider: str = "", speech_voice: str = "system",
                  tts_voice: str = "", speech_rate: float = 0.5, confirmations: bool = True,
                  pointer_tolerance: str = "standard") -> dict:
    """Task data travels over the child's stdin, never through a shell."""
    task = task.strip()
    provider, decider = provider.strip(), decider.strip()
    if not task and not (voice or realtime):
        raise ValueError("Enter a task or use the microphone.")
    if not provider or not decider:
        raise ValueError("Choose a planner and safety checker.")
    live_provider, tts_voice = live_provider.strip(), tts_voice.strip()
    if len(live_provider) > 12000 or len(tts_voice) > 256:
        raise ValueError("Live provider or speech voice is too long.")
    if speech_voice not in {"system", "openai"}:
        raise ValueError("Choose the system or OpenAI speech engine.")
    if isinstance(speech_rate, bool) or not isinstance(speech_rate, (int, float)) or not 0 <= speech_rate <= 1:
        raise ValueError("Speech rate must be from 0 to 1.")
    if type(confirmations) is not bool:
        raise ValueError("Confirmations must be enabled or disabled.")
    if pointer_tolerance not in {"sensitive", "standard", "assistive"}:
        raise ValueError("Choose a pointer tolerance.")
    selected_mode = mode if mode is not None else ("drive" if live else "dry-run")
    consent = drive_consent is True or (drive_consent is None and mode is None and live is True)
    if selected_mode not in MODES.values():
        raise ValueError("Choose a way to get help.")
    if selected_mode == "drive" and not consent:
        raise ValueError("Allow computer control before starting this mode.")
    if capture not in CAPTURES.values():
        raise ValueError("Choose Screen or Private capture.")
    if type(display) is not int or display < 1:
        raise ValueError("Choose a display.")
    target = normalize_target(target)
    if (capture == "app" or selected_mode == "background") and target is None:
        raise ValueError("Choose an app for this mode.")
    return dict(type="start", text=task, provider=provider, decider=decider, display=display,
                mode=selected_mode, capture=capture, target=target,
                drive_consent=selected_mode == "drive" and consent, voice=bool(voice or realtime),
                realtime=bool(realtime), speech=bool(speech), keep_alive=True,
                live_provider=live_provider, speech_voice=speech_voice, tts_voice=tts_voice,
                speech_rate=float(speech_rate), confirmations=confirmations,
                pointer_tolerance=pointer_tolerance,
                live=selected_mode == "drive")


def _python_console() -> str:
    """Use python.exe even when the desktop shortcut runs pythonw.exe."""
    executable = Path(sys.executable)
    if executable.name.lower() == "pythonw.exe":
        console = executable.with_name("python.exe")
        if console.is_file():
            return str(console)
    return sys.executable


def worker_command() -> list[str]:
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).with_name("FreefallWorker.exe")
        if not executable.is_file():
            raise FileNotFoundError("FreefallWorker.exe is missing; extract the complete application folder")
        return [str(executable)]
    return [_python_console(), "-m", "freefall.windows_worker"]


def credential_environment(provider: str, decider: str, *, include_stt: bool = False,
                           include_live: bool = False, include_speech: bool = False,
                           live_provider: str | None = None) -> dict[str, str]:
    """Saved credentials are handed only to the worker, never logged."""
    from .cli import _key_vendor
    from .windows_credentials import get_key

    cfg = load_config()
    env = os.environ.copy()
    specs = [provider, decider]
    if include_stt:
        specs.append(cfg.stt)
    if include_live:
        specs.extend((live_provider or cfg.live_provider, cfg.grounder))
    if include_speech:
        specs.append(getattr(cfg, "tts", ""))
    for vendor in dict.fromkeys(_key_vendor(spec) for spec in specs if spec):
        names = cfg.key_envs.get(vendor or "", [])
        if any(env.get(name) for name in names):
            continue
        for name in names:
            value = get_key(name)
            if value:
                env[name] = value
                break
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if not getattr(sys, "frozen", False):
        source = str(Path(__file__).resolve().parent.parent)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (source, env.get("PYTHONPATH", ""))))
    return env


def hotkey_bindings(value: str) -> tuple[str, str]:
    from .windows_shell import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, parse_hotkey

    parsed = parse_hotkey(value)
    if parsed.modifiers & MOD_WIN:
        raise ValueError("Use Ctrl, Alt or Shift for the talk shortcut.")
    modifiers = [name for bit, name in ((MOD_CONTROL, "Control"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"))
                 if parsed.modifiers & bit]
    key = parsed.label.rsplit("+", 1)[-1]
    key = {"Space": "space", "Esc": "Escape", "Enter": "Return", "PageUp": "Prior",
           "PageDown": "Next", "Del": "Delete", "Backspace": "BackSpace"}.get(key, key)
    if len(key) == 1:
        key = key.lower()
    return "<" + "-".join([*modifiers, "KeyPress", key]) + ">", f"<KeyRelease-{key}>"


class FreefallDesktop(DesktopController):
    """Public desktop entry point; views and control live in the UI module."""

    def __init__(self, root: tk.Tk, *, hotkeys: tuple[str, str] | None = None) -> None:
        super().__init__(root, hotkeys=hotkeys)


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Freefall for Windows")
    parser.add_argument("--self-test", type=Path, metavar="REPORT", help="create a hidden UI, check native integration and exit")
    args = parser.parse_args()
    if sys.platform != "win32":
        print("The Freefall desktop shell is available on Windows.", file=sys.stderr)
        return 2
    from ._win32 import ensure_dpi_aware

    ensure_dpi_aware()
    root = tk.Tk()
    if args.self_test:
        root.withdraw()
    test_hotkeys = ("Ctrl+Alt+Shift+F24", "Ctrl+Alt+Shift+F23") if args.self_test else None
    app = FreefallDesktop(root, hotkeys=test_hotkeys)
    result_code = 0
    result = {}
    if args.self_test:
        for child in root.winfo_children():
            if isinstance(child, tk.Toplevel):
                child.withdraw()

        def inspect() -> None:
            nonlocal result_code, result
            try:
                app._handle_worker_event(dict(type="frame", region=[-100, 0, 1000, 800], width=500, height=400))
                app._handle_protocol(dict(type="task.updated", data=dict(task_id=1, title="Desktop check", state="active", notes=["Ready"])))
                app._handle_protocol(dict(type="say", data=dict(text="Ready when you are")))
                app._handle_worker_event(dict(type="guide", x=100, y=100, label="Desktop check"))
                app._handle_worker_event(dict(type="ink", shape="rect", params=dict(x=10, y=10, w=40, h=30)))
                result = dict(ui="created", mode=app.mode.get(), worker=worker_command(),
                              tray_available=bool(getattr(app.shell, "available", False)), tray_status=app.shell.status,
                              start_button=str(app.start_button["state"]), stop_button=str(app.stop_button["state"]),
                              tasks=len(app._tasks), talk_shortcut=app.ptt_hotkey.get(),
                              overlay=app.overlay.diagnostics() if app.overlay else None)
                if not result["tray_available"] or not result["overlay"]:
                    result_code = 1
                args.self_test.parent.mkdir(parents=True, exist_ok=True)
                args.self_test.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            except Exception as exc:
                result_code = 1
                result = dict(ui="failed", error=str(exc))
            finally:
                app._close()
        root.after(500, inspect)
    try:
        root.mainloop()
    finally:
        if app.process is not None and app.process.stdin:
            try:
                app._send({"type": "shutdown"})
            except OSError:
                pass
            app.process.stdin.close()
        app._overlay_call("close")
        app.shell.stop()
    if args.self_test:
        result["cleanup"] = dict(tray_stopped=not app.shell.running,
                                 overlay_closed=app.overlay.closed if app.overlay else False)
        if not all(result["cleanup"].values()):
            result_code = 1
        args.self_test.parent.mkdir(parents=True, exist_ok=True)
        args.self_test.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result_code


if __name__ == "__main__":
    raise SystemExit(main())
