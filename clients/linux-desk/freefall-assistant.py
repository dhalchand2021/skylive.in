#!/usr/bin/env python3
"""FreeFall assistant: type or speak, read and hear the answer."""

from __future__ import annotations

import argparse
import collections
import contextlib
import difflib
import functools
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent / "assistant.json"
APP_ID = "com.freefall.assistant"


def load_config(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        cfg = json.load(handle)
    if not isinstance(cfg, dict):
        raise SystemExit(f"{path}: expected a JSON object")
    return cfg


def http_json(url: str, payload: dict, timeout: float) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8") or "{}"
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"error": raw.strip() or f"HTTP {exc.code}"}
        return exc.code, parsed


JOURNAL_MAX_BYTES = 2_000_000


def journal_path() -> Path | None:
    """Always on (owner reports 'it doesn't work' must be diagnosable): env override, else
    ~/.local/state/freefall/assistant.jsonl, rotated to .1 past 2 MB."""
    raw = os.environ.get("FREEFALL_ASSISTANT_JOURNAL", "").strip()
    if raw:
        return Path(raw).expanduser()
    path = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "freefall" / "assistant.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > JOURNAL_MAX_BYTES:
            os.replace(path, path.with_suffix(".jsonl.1"))
    except OSError:
        return None
    return path


def journal_write(event: str, payload: dict) -> None:
    path = journal_path()
    if path is None:
        return
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": event}
    row.update(payload)
    try:
        # it holds everything the user asked for: readable by them only
        with open(path, "a", encoding="utf-8", opener=lambda name, flags: os.open(name, flags, 0o600)) as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def reasoning_tokens(usage: dict):
    """Read the reasoning-token count from either usage spelling."""
    for key in ("completion_tokens_details", "output_tokens_details"):
        details = usage.get(key)
        if isinstance(details, dict) and "reasoning_tokens" in details:
            return details["reasoning_tokens"]
    return usage.get("reasoning_tokens")


def transcribe(cfg: dict, wav: Path) -> str:
    import uuid

    boundary = f"----FreeFall{uuid.uuid4().hex}"
    parts = [f"--{boundary}\r\n".encode()]
    for name, value in (
        ("model", cfg["stt_model"]),
        ("language", cfg["stt_language"]),
        ("response_format", "json"),
    ):
        parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n--{boundary}\r\n'.encode())
    parts.append(
        'Content-Disposition: form-data; name="file"; filename="take.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode()
    )
    parts.append(wav.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    request = urllib.request.Request(
        cfg["stt_url"],
        data=b"".join(parts),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=float(cfg["stt_timeout_seconds"])) as response:
            data = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace") or "{}"
        try:
            raise RuntimeError(str(json.loads(raw).get("error") or f"HTTP {exc.code}")) from exc
        except json.JSONDecodeError:
            raise RuntimeError(f"HTTP {exc.code}") from exc
    return spoken_words(data.get("text") or "")


def spoken_words(text: str) -> str:
    """Whisper describes sounds as "(upbeat music)" or "[BLANK_AUDIO]": leading notes are dropped, they are no request."""
    words = re.sub(r"^(\s*(\([^)]*\)|\[[^\]]*\]|\*[^*]*\*|[\u2669-\u266c]+))+", "", text)
    return words.strip()


def say_command(cfg: dict, text: str) -> list:
    return [
        cfg["say_bin"],
        "--voice",
        str(cfg.get("say_voice", "bf_emma")),
        "--speed",
        str(int(cfg.get("say_speed", 170))),
        text,
    ]


def speak(cfg: dict, text: str) -> subprocess.CompletedProcess:
    if not text.strip():
        raise RuntimeError("nothing to say")
    return subprocess.run(say_command(cfg, text), check=False, capture_output=True, text=True, timeout=300)


class Voice:
    """Says one sentence after another; hush() is silence at once (the user spoke, typed or pressed stop)."""

    def __init__(self, cfg: dict, on_status=lambda _text: None):
        self.cfg, self.on_status = cfg, on_status
        self._lines: collections.deque = collections.deque()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._busy = False

    def say(self, text: str) -> None:
        if not text.strip():
            return
        with self._lock:
            self._lines.append(text)
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._speak_all, daemon=True).start()

    def hush(self) -> None:
        with self._lock:
            self._lines.clear()
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()

    def _speak_all(self) -> None:
        while True:
            with self._lock:
                if not self._lines:
                    self._busy = False
                    break
                text = self._lines.popleft()
                try:
                    proc = self._proc = subprocess.Popen(
                        say_command(self.cfg, text),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                    )
                except OSError as exc:
                    journal_write("error", {"stage": "speak", "detail": str(exc)})
                    self.on_status(f"speech error: {exc}")
                    continue
            detail = (proc.communicate()[0] or "").strip()
            journal_write("speak", {"returncode": proc.returncode, "chars": len(text), "detail": detail})
            if proc.returncode not in (0, 143, -signal.SIGTERM):
                self.on_status(f"speech error: {detail or proc.returncode}"[:90])


def widget_label(widget: object) -> str:
    getter = getattr(widget, "get_label", None)
    if callable(getter):
        try:
            value = getter()
        except Exception:  # noqa: BLE001
            return type(widget).__name__
        if isinstance(value, str) and value:
            return value
    tip = getattr(widget, "get_tooltip_text", None)
    if callable(tip):
        try:
            value = tip()
        except Exception:  # noqa: BLE001
            value = None
        if isinstance(value, str) and value:
            return value
    return type(widget).__name__


def overlay_size(cfg: dict) -> tuple[int, int]:
    o = cfg.get("overlay") or {}
    if (cfg.get("desk") or {}).get("enabled"):  # live picture on top, conversation below
        return int(o.get("desk_width", 480)), int(o.get("desk_height", 460))
    return int(o.get("width", 380)), int(o.get("height", 300))


def overlay_css(cfg: dict) -> str:
    """a very transparent, small on-screen element. The window is transparent;
    one rounded translucent panel carries everything, buttons are icon-sized."""
    o = cfg.get("overlay") or {}
    try:
        alpha = float(o.get("opacity", 0.62))
    except (TypeError, ValueError):
        alpha = 0.62
    alpha = round(min(0.95, max(0.25, alpha)), 2)
    return f"""
window.ff-overlay, window.ff-overlay.background {{ background-color: transparent; box-shadow: none; }}
.ff-panel {{ background-color: rgba(16, 18, 24, {alpha}); border-radius: 14px;
             border: 1px solid rgba(255, 255, 255, 0.10); padding: 6px; }}
.ff-panel scrolledwindow, .ff-panel textview, .ff-panel textview text {{ background-color: transparent; color: #f1f3f7; }}
.ff-panel textview {{ font-size: 12px; }}
.ff-panel .ff-input {{ border-radius: 8px; background-color: rgba(255, 255, 255, 0.10);
                       border: 1px solid transparent; padding: 5px 0; }}
.ff-panel .ff-input:focus-within {{ border-color: rgba(233, 84, 32, 0.9); }}
.ff-panel .ff-input textview text {{ color: #ffffff; caret-color: #ffffff; }}
.ff-panel .ff-question {{ font-size: 12px; color: #ffffff; padding: 5px 8px; border-radius: 8px;
                          background-color: rgba(233, 84, 32, 0.35); }}
.ff-panel .ff-question button {{ padding: 2px 12px; background-image: none; box-shadow: none;
                                 background-color: rgba(255, 255, 255, 0.16); color: #ffffff; }}
.ff-panel .ff-question button:hover {{ background-color: rgba(255, 255, 255, 0.30); }}
.ff-panel .ff-hint {{ font-size: 12px; color: #ffffff; opacity: 0.5; }}
.ff-panel button {{ min-height: 22px; min-width: 22px; padding: 2px 4px; border-radius: 7px;
                    background-color: transparent; color: #e8ebf2; }}
.ff-panel button:hover {{ background-color: rgba(255, 255, 255, 0.12); }}
.ff-panel button:checked {{ background-color: rgba(255, 255, 255, 0.08); color: #ffffff; }}
.ff-panel .ff-picture {{ border-radius: 8px; border: 2px solid rgba(255, 255, 255, 0.12); background-color: #000000; }}
.ff-panel .ff-picture:focus {{ border-color: #e95420; }}
.ff-panel .ff-count {{ font-size: 11px; color: #ffffff; opacity: 0.85; font-feature-settings: "tnum"; }}
.ff-panel .ff-title {{ font-size: 11px; font-weight: bold; color: #ffffff; opacity: 0.85; }}
.ff-panel .ff-listening {{ background-color: rgba(233, 84, 32, 0.85); }}
.ff-panel .ff-status {{ font-size: 10px; color: #ffffff; opacity: 0.65; }}
"""


def record(cfg: dict, out: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [
            cfg["hear_bin"],
            "--max",
            str(int(cfg["hear_max_seconds"])),
            "--silence-ms",
            str(int(cfg["hear_silence_ms"])),
            "--out",
            str(out),
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=float(cfg["hear_max_seconds"]) + 30,
    )


# --- action layer -----------------------------------------------------------
# The model drives these through OpenAI tool calling (vLLM `tools`, tool_choice
# auto). Every tool runs locally as the desktop user. There is deliberately no
# shell tool, no file deletion and no shutdown; close_app needs a typed/spoken yes.


EXTRA_APP_DIRS = (
    "~/.local/share",
    "/var/lib/snapd/desktop",
    "/var/lib/flatpak/exports/share",
    "~/.local/share/flatpak/exports/share",
)


def widen_data_dirs() -> None:
    """Snap/flatpak/user .desktop dirs are missing when launched outside GNOME."""
    current = [d for d in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":") if d]
    for raw in EXTRA_APP_DIRS:
        path = os.path.expanduser(raw)
        if raw.startswith("~/.local/share") and raw == "~/.local/share":
            continue  # XDG_DATA_HOME, always searched by GIO
        if os.path.isdir(os.path.join(path, "applications")) and path not in current:
            current.append(path)
    os.environ["XDG_DATA_DIRS"] = ":".join(current)
    # GIO hides entries whose Exec is not on PATH; ~/.profile puts these on the
    # login PATH, but a GNOME-launched or ssh process can lack them.
    path = [p for p in os.environ.get("PATH", "/usr/bin:/bin").split(":") if p]
    for extra in ("~/.local/bin", "~/bin", "/usr/games", "/snap/bin"):
        full = os.path.expanduser(extra)
        if os.path.isdir(full) and full not in path:
            path.append(full)
    os.environ["PATH"] = ":".join(path)


@dataclass
class AppEntry:
    app_id: str
    name: str
    generic: str
    keywords: list
    exe: str
    show: bool
    filename: str
    exec_line: str = field(default="")


# Spoken names GNOME users say that are not in the .desktop text.
ALIASES = {
    "files": ["org.gnome.nautilus.desktop", "nautilus.desktop"],
    "file manager": ["org.gnome.nautilus.desktop", "nautilus.desktop"],
    "file browser": ["org.gnome.nautilus.desktop", "nautilus.desktop"],
    "nautilus": ["org.gnome.nautilus.desktop"],
    "settings": ["org.gnome.settings.desktop", "gnome-control-center.desktop"],
    "system settings": ["org.gnome.settings.desktop", "gnome-control-center.desktop"],
    "terminal": ["org.gnome.ptyxis.desktop", "org.gnome.terminal.desktop", "org.gnome.console.desktop"],
    "text editor": ["org.gnome.texteditor.desktop", "org.gnome.gedit.desktop", "gedit.desktop"],
    "editor": ["org.gnome.texteditor.desktop", "org.gnome.gedit.desktop"],
    "browser": ["firefox_firefox.desktop", "firefox.desktop", "google-chrome.desktop", "chromium_chromium.desktop"],
    "web browser": ["firefox_firefox.desktop", "firefox.desktop", "google-chrome.desktop"],
    "calculator": ["org.gnome.calculator.desktop"],
}

FILLER = re.compile(r"\b(the|a|an|app|application|program|please|my)\b")


def norm(text: str) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    return re.sub(r"\s+", " ", FILLER.sub(" ", text)).strip()


def display_name(name: str, app_id: str) -> str:
    """Ubuntu's Steam entry is named "Install Steam" even once installed."""
    stem = app_id.rsplit(".desktop", 1)[0].split(".")[-1].lower()
    if name.lower().startswith("install ") and name[8:].strip().lower() == stem:
        return name[8:].strip()
    return name


def build_app_index() -> list:
    import gi

    gi.require_version("Gio", "2.0")
    from gi.repository import Gio

    entries = []
    for info in Gio.AppInfo.get_all():
        app_id = info.get_id() or ""
        if not app_id or app_id == "freefall-assistant.desktop":
            continue
        getter = getattr(info, "get_keywords", None)
        keywords = list(getter() or []) if callable(getter) else []
        exe = Path((info.get_executable() or "").split()[0] if info.get_executable() else "").name
        generic = info.get_generic_name() if hasattr(info, "get_generic_name") else ""
        filename = info.get_filename() if hasattr(info, "get_filename") else ""
        entries.append(
            AppEntry(
                app_id,
                display_name(info.get_display_name() or info.get_name() or app_id, app_id),
                generic or "",
                [k.lower() for k in keywords],
                exe,
                bool(info.should_show()),
                filename or "",
                info.get_commandline() or "",
            )
        )
    return entries


def score_app(query: str, app: AppEntry) -> float:
    name = norm(app.name)
    stem = norm(app.app_id.rsplit(".desktop", 1)[0].split(".")[-1].replace("_", " "))
    exe = norm(app.exe)
    if query in (name, stem):
        score = 100.0
    elif query == exe:
        score = 60.0  # games whose Exec is `steam steam://...` must not beat Steam
    elif name.startswith(query + " ") or query in name.split():
        score = 80.0
    elif query in name:
        score = 70.0
    elif query in (norm(app.generic), *app.keywords) or query in norm(app.generic).split():
        score = 50.0
    else:
        score = 45.0 * max(
            difflib.SequenceMatcher(None, query, name).ratio(),
            difflib.SequenceMatcher(None, query, stem).ratio(),
        )
        if score < 32:
            return 0.0
    if not app.show:
        score -= 15
    if "install" in name and "install" not in query:
        score -= 10
    return score


def resolve_app(query: str, index: list) -> list:
    """Best-first matches for a spoken app name; [] when nothing is close."""
    q = norm(query)
    if not q:
        return []
    by_id = {a.app_id.lower(): a for a in index}
    for alias_id in ALIASES.get(q, []):
        if alias_id in by_id:
            rest = [a for a in resolve_app_scored(q, index) if a.app_id.lower() != alias_id]
            return [by_id[alias_id], *rest]
    hits = resolve_app_scored(q, index)
    plain = re.sub(r"^(org )?gnome\s*", "", re.sub(r"[-._]", " ", query.strip().lower())).strip()
    if not hits and plain and norm(plain) != q:  # "gnome-paint": a guess after the pattern of real names
        return resolve_app(plain, index)
    return hits


def resolve_app_scored(q: str, index: list) -> list:
    scored = [(score_app(q, a), a) for a in index]
    scored = [(s, a) for s, a in scored if s > 0]
    scored.sort(key=lambda pair: (-pair[0], len(pair[1].name)))
    return [a for _s, a in scored[:5]]


_DESK: dict = {"env": None, "required": False}


def use_desk(env: dict | None, required: bool = False) -> None:
    """From here on every launch, window call and process check is about FreeFall's own desktop.
    required with no env = it should have one but it is down: every tool refuses, none uses the real desktop."""
    _DESK["env"], _DESK["required"] = env, required or env is not None
    _DESKTOP.clear()


def same_desk(env: dict | None) -> bool:
    """False when FreeFall's desktop ended or was restarted since start_desk(): it has a new bus address every time."""
    mine = _DESK["env"]
    return bool(mine and env and mine.get("DBUS_SESSION_BUS_ADDRESS") == env.get("DBUS_SESSION_BUS_ADDRESS"))


def desk_current() -> bool:
    import ff_vdesk

    desk = ff_vdesk.VirtualDesk()
    return same_desk(desk.env()) and desk.running()


def on_desk(environ: bytes, no: int | None = None) -> bool:
    """Does this process belong to FreeFall's desktop no (default: the one we work on)?"""
    import ff_vdesk

    mine = str(ff_vdesk.CURRENT if no is None else no)
    env = dict(v.split(b"=", 1) for v in environ.split(b"\0") if b"=" in v)
    return env.get(b"FREEFALL_DESK") == b"1" and env.get(b"FREEFALL_DESK_NO", b"0").decode("ascii", "replace") == mine


def alone() -> bool:
    """No other agent is at work on this computer (they share the home folder)."""
    import ff_desks
    import ff_vdesk

    return not ff_desks.others_busy(ff_vdesk.runtime_dir(), ff_vdesk.CURRENT)


def desk_answers(env: dict) -> bool:
    """Is the shell of that desktop up? (its extension answers on its bus)"""
    try:
        return bool(ff_desktop.gio_bus_call(env)("Geometry"))
    except ff_desktop.DesktopError:
        return False


def start_desk() -> dict:
    """Bring up FreeFall's desktop (or join the running one) and point all tools at it."""
    import ff_vdesk

    use_desk(None, required=True)
    geo: dict = {}

    def ready(env: dict) -> bool:
        try:
            geo.update(ff_desktop.gio_bus_call(env)("Geometry"))
            return True
        except ff_desktop.DesktopError:
            return False

    env = ff_vdesk.VirtualDesk().start(ready)
    if geo.get("display"):  # its own XWayland, for X11 apps
        env.update(DISPLAY=geo["display"], XAUTHORITY=geo.get("xauthority", ""))
    use_desk(env)
    return {"env": env, "size": (int(geo["width"]), int(geo["height"]))}


def watch_desk(no: int) -> dict:
    """An agent's running desktop, only to show it: the tools stay on ours, and nothing is started."""
    import ff_vdesk

    env = ff_vdesk.VirtualDesk(no=no).env()
    if env is None:
        raise RuntimeError("that agent's desktop is closed")
    geo = ff_desktop.gio_bus_call(env)("Geometry")
    return {"env": env, "size": (int(geo["width"]), int(geo["height"]))}


def session_env(base: dict | None = None, proc_root: str = "/proc") -> dict:
    """The live desktop session env, even when we run from ssh or --once.

    DISPLAY/XAUTHORITY come from this user's Xwayland argv (`:0 ... -auth FILE`),
    so X11 apps (Steam) never start without a display ("Unable to open a
    connection to X" dialogs)."""
    if base is None and _DESK["env"] is not None:
        return dict(_DESK["env"])
    if base is None and _DESK["required"]:
        raise ff_desktop.DesktopError("my own desktop is not running, so I did nothing (yours is never used)")
    env = dict(os.environ if base is None else base)
    uid = os.getuid()
    runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"
    env["XDG_RUNTIME_DIR"] = runtime
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={runtime}/bus")
    if os.path.exists(os.path.join(runtime, "wayland-0")):
        env.setdefault("WAYLAND_DISPLAY", "wayland-0")
    for entry in Path(proc_root).iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != uid or (entry / "comm").read_text().strip() != "Xwayland":
                continue
            argv = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        args = [a.decode("utf-8", "replace") for a in argv if a]
        display = next((a for a in args[1:] if re.fullmatch(r":\d+", a)), None)
        if display:
            env["DISPLAY"] = display
            if "-auth" in args and args.index("-auth") + 1 < len(args):
                env["XAUTHORITY"] = args[args.index("-auth") + 1]
            break
    env.setdefault("DISPLAY", ":0")
    # a GDK_BACKEND forced by our own launcher must not leak into launched apps
    env.pop("GDK_BACKEND", None)
    return env


def spawn_detached(argv: list, timeout: float = 15) -> tuple[bool, str]:
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            start_new_session=True,
            check=False,
            env=session_env(),
        )
    except FileNotFoundError:
        return False, f"{argv[0]} not installed"
    except subprocess.TimeoutExpired:
        return True, "launcher still running (treated as started)"
    detail = (done.stderr or done.stdout or "").strip()[:300]
    return done.returncode == 0, detail or f"exit {done.returncode}"


LAUNCHER_EXES = {
    "env",
    "sh",
    "bash",
    "flatpak",
    "snap",
    "xdg-open",
    "gio",
    "python3",
    "python",
    # generic runtimes: their name says nothing about WHICH app runs ("Medication Import"
    # was listed running because some other node process existed)
    "node",
    "nodejs",
    "electron",
    "java",
    "wine",
    "mono",
    "dotnet",
    "ruby",
    "perl",
    "gjs",
    "AppRun",
}


def process_names(app: AppEntry) -> set:
    """Binary names (exe basename or 15-char comm) that mean this app is running."""
    if "://" in app.exec_line:
        return set()  # a shortcut handled by another program (steam://, http://)
    names = set()
    if app.exe and app.exe not in LAUNCHER_EXES:
        names.add(app.exe)
    stem = app.app_id.rsplit(".desktop", 1)[0].split(".")[-1].split("_")[0].lower()
    if stem and stem not in LAUNCHER_EXES:
        names.add(stem)
    return names | {n[:15] for n in names}


def processes_for(app: AppEntry) -> list:
    """Literal PIDs of this user's processes whose exe or comm is the app's binary."""
    names = process_names(app)
    if not names:
        return []
    pids = []
    me = os.getuid()
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            if entry.stat().st_uid != me:
                continue
            comm = (entry / "comm").read_text().strip()
            try:
                exe = Path(os.readlink(entry / "exe")).name
            except OSError:
                exe = ""
        except OSError:
            continue
        if comm in names or exe in names:
            if (
                _DESK["env"] is not None
            ):  # the user's own copy of the app on the real desktop is not ours to see or close
                try:
                    if not on_desk((entry / "environ").read_bytes()):
                        continue
                except OSError:
                    continue
            pids.append(int(entry.name))
    return sorted(pids)


_DESKTOP: dict = {}
sys.path.insert(0, str(Path(__file__).resolve().parent))
import ff_desktop  # noqa: E402
import ff_gate  # noqa: E402
import ff_llm  # noqa: E402

AGENT_MIN_VERSION = 3  # extension v3 = screenshots + pointer + typing
DEFAULT_CHAT_URL = "http://127.0.0.1:8000/v1/chat/completions"


def gate_of(ctx: dict):
    """The safety gate for this request (ff_gate), or None when the config turns it off."""
    if "gate" not in ctx:
        ctx["gate"] = ff_gate.from_config(ctx.get("cfg") or {}, ctx.get("confirm"))
    return ctx["gate"]


def gate_refuses(ctx: dict, app: str | None, *actions: dict) -> dict | None:
    """The answer for a direct tool whose keys or text the safety gate does not let through."""
    gate = gate_of(ctx)
    if gate is None:
        return None
    wins = desktop(ctx).find(app) if app else [w for w in desktop(ctx).windows() if w.get("focus")]
    try:
        for action in actions:
            gate.check(action, wins[0] if wins else None, str(ctx.get("user_text", "")))
    except ff_gate.Denied as exc:
        return {"ok": False, "error": f"refused: {exc}"}
    except ff_gate.Declined as exc:
        return {
            "ok": False,
            "needs_confirmation": True,
            "error": f"not done without a yes: {exc}",
            "declined": str(exc),
        }
    return None


def spoken_to(ctx: dict):
    """True as soon as the user says something or presses stop: whatever the model is answering is then out of date."""
    inbox, stopped = ctx.get("inbox"), ctx.get("should_stop") or (lambda: False)
    return lambda: bool(stopped() or (inbox is not None and inbox.pending()))


def so_far(history: list, turns: int = 4, chars: int = 300) -> str:
    """The last turns in short, so that "make it bigger" means something to the screen agent."""
    return "\n".join(
        f"{'user' if m['role'] == 'user' else 'you'}: {' '.join(str(m['content']).split())[:chars]}"
        for m in history[-2 * turns :]
    )


def open_anything(what: str, ctx: dict) -> dict:
    """An app by name, a file or folder by path, a page by address."""
    what = what.strip()
    if what.startswith(("/", "~")):
        return tool_open_path({"path": what}, ctx)
    if re.match(r"(https?://|www\.)\S+$|[\w-]+(\.[\w-]+)*\.[a-z]{2,}/\S*$", what, re.I):
        return tool_open_url({"url": what}, ctx)
    return tool_open_app({"name": what}, ctx)


_OPENED: set = set()  # windows FreeFall opened itself on its own desktop: the oldest are closed when there are many


def tool_computer(args: dict, ctx: dict) -> dict:
    """The see, decide, act loop (ff_agent): any app, verified on screen. Needs extension v3 (one re-login)."""
    task = str(args.get("task", "")).strip()
    if not task:
        return {"ok": False, "error": "empty task"}
    if refusal(task):
        return {"ok": False, "error": REFUSAL}
    call = ctx.get("desktop_call") or ff_desktop.gio_bus_call(session_env())
    try:
        version = int(call("Version"))
    except ff_desktop.DesktopError as exc:
        return {"ok": False, "error": str(exc)}
    if version < AGENT_MIN_VERSION:
        return {"ok": False, "error": "screen control is installed but not active yet (log out and back in once)"}
    import ff_agent

    cfg = ctx.get("cfg") or {}
    agent_cls = ctx.get("agent_cls") or ff_agent.Agent
    video = bool(cfg.get("video", True))
    agent = agent_cls(
        call=call,
        chat=ff_agent.http_chat(
            {
                "chat_url": cfg.get("chat_url", DEFAULT_CHAT_URL),
                "chat_model": cfg.get("chat_model", ""),
                "thinking": bool(cfg.get("thinking", False)),
            },
            cancel=spoken_to(ctx),
        ),
        inbox=ctx.get("inbox"),
        on_say=ctx.get("say"),
        background=so_far(ctx.get("history") or []),
        clip=video,
        film_every=0.25 if video else 0.0,
        open_app=lambda what: open_anything(what, ctx),
        on_step=ctx.get("progress"),
        hold=ctx.get("hold") or ((lambda: False) if _DESK["env"] is not None else None),
        should_stop=ctx.get("should_stop"),
        gate=gate_of(ctx),
        mine=_OPENED if _DESK["env"] is not None else None,  # only on FreeFall's own desktop
        alone=ctx.get("alone") or alone,
    )
    out = agent.run(task)
    out["log"] = list(out.get("log") or [])[-6:]
    if not out.get("ok") and not out.get("needs_confirmation"):
        out["error"] = f"{out.get('status')}: {out.get('summary')}"
    return out


def desktop(ctx: dict):
    """ff_desktop.Desktop bound to the live session (window control + keyboard); tests inject their own."""
    if ctx.get("desktop") is not None:
        return ctx["desktop"]
    if "d" not in _DESKTOP:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import ff_desktop

        _DESKTOP["d"] = ff_desktop.Desktop(env=session_env())
    return _DESKTOP["d"]


def desktop_error(exc: Exception) -> dict:
    return {"ok": False, "error": str(exc)}


def wait_started(app: "AppEntry", ctx: dict, seconds: float = 8.0) -> bool:
    """Proof the launch did something: a process of the app, or a window of it."""
    for _ in range(int(seconds / 0.5)):
        if processes_for(app):
            return True
        try:
            d = desktop(ctx)
            if d.available() and d.find(app.name):
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    return False


def tool_open_app(args: dict, ctx: dict) -> dict:
    query = str(args.get("name", "")).strip()
    hits = resolve_app(query, ctx["index"])
    if not hits:
        return {"ok": False, "error": f"no installed app matches {query!r}"}
    app = hits[0]
    before = set(processes_for(app))
    ok, detail = spawn_detached(["gtk-launch", app.app_id])
    result = {
        "ok": ok,
        "app": app.name,
        "id": app.app_id,
        "already_running": bool(before),
        "other_matches": [h.name for h in hits[1:4]],
    }
    if not ok:
        result["error"] = detail
    elif not before and process_names(app):
        result["verified"] = wait_started(app, ctx)
        if not result["verified"]:
            result["note"] = (
                f"started the launcher but {app.name} is not confirmed running yet; "
                "tell the user it may still be starting"
            )
    return result


def tool_focus_app(args: dict, ctx: dict) -> dict:
    d = desktop(ctx)
    if d.available():
        wins = d.find(str(args.get("name", "")))
        if wins:
            try:
                win = d.focus(wins[0])
            except Exception as exc:  # noqa: BLE001
                return desktop_error(exc)
            return {"ok": True, "app": win.get("app_name"), "title": win.get("title"), "method": "window focus"}
    # no extension (or no window): re-activating the .desktop entry makes a
    # running single-instance app present its window.
    result = tool_open_app(args, ctx)
    result["method"] = "re-activate via gtk-launch"
    return result


def tool_list_running(_args: dict, ctx: dict) -> dict:
    running = []
    for app in ctx["index"]:
        if app.show and app.exe and processes_for(app):
            running.append(app.name)
    return {"ok": True, "running": sorted(set(running))}


def tool_list_windows(_args: dict, ctx: dict) -> dict:
    d = desktop(ctx)
    if not d.available():
        out = tool_list_running(_args, ctx)
        out["note"] = "window titles unavailable until window control is active; these are running apps"
        return out
    import ff_desktop

    wins = [w for w in d.windows() if not ff_desktop.is_assistant(w)]
    return {
        "ok": True,
        "windows": [{"app": w.get("app_name") or w.get("wm_class"), "title": w.get("title")} for w in wins],
    }


def tool_type_text(args: dict, ctx: dict) -> dict:
    try:
        text = str(args.get("text", "")) + ("\n" if args.get("press_enter") else "")
        refused = gate_refuses(ctx, args.get("app") or None, {"action": "type", "text": text})
        if refused:
            return refused
        out = desktop(ctx).type_into(args.get("app") or None, str(args.get("text", "")), bool(args.get("press_enter")))
    except Exception as exc:  # noqa: BLE001
        return desktop_error(exc)
    return {"ok": True, **out}


def tool_press_keys(args: dict, ctx: dict) -> dict:
    try:
        refused = gate_refuses(ctx, args.get("app") or None, {"action": "key", "keys": str(args.get("keys", ""))})
        if refused:
            return refused
        out = desktop(ctx).keys_into(args.get("app") or None, str(args.get("keys", "")))
    except Exception as exc:  # noqa: BLE001
        return desktop_error(exc)
    return {"ok": True, **out}


def is_affirmative(text: str) -> bool:
    t = norm(text)
    if not t or "no" in t.split() or "wait" in t.split() or "?" in text:
        return False
    return bool(re.match(r"^(yes|yeah|yep|yup|sure|confirm|confirmed|ok|okay|do it|go ahead)\b", t))


PENDING_CLOSE: dict = {}  # app_id -> monotonic time we asked "close it?"
CLOSE_ASK_TTL = 180.0
_CLOSE_WORDS = re.compile(r"\b(clos(e|es|ing)|clear|quit|exit|shut|get rid of)\b", re.I)
_CLOSE_NOT = re.compile(r"\b(do not|don'?t|never|without)\b[^.,;]*\b(clos|clear|quit|exit|shut)", re.I)
_ALL = {"all", "everything", "all windows", "every window", "all apps", "all open windows", "the rest"}


def asked_to_close(text: str) -> bool:
    return bool(_CLOSE_WORDS.search(text or "")) and not _CLOSE_NOT.search(text or "")


def close_refused(ctx: dict, names: list, count: int = 1) -> dict | None:
    """With the safety gate on, closing always asks: one question for everything that is about to close."""
    gate, what = gate_of(ctx), ", ".join(names)
    if gate is None or (
        gate.confirm and gate.confirm(f"Close {what}?" if count == 1 else f"Close {count} windows: {what}?")
    ):
        return None
    return {
        "ok": False,
        "needs_confirmation": True,
        "error": f"not closed without a yes: {what}",
        "declined": f"Close {what}",
    }


def close_windows(d, windows: list, ctx: dict) -> dict:
    """Ask each window to close, then look which ones really did. One that asks about unsaved work gets it saved."""
    wanted = {str(w["id"]): w for w in windows}
    names = sorted({str(w.get("app_name") or w.get("title")) for w in windows})
    refused = close_refused(ctx, names, len(windows))
    if refused:
        return refused

    def left() -> list:
        for _ in range(8):
            still = [w for w in d.windows() if str(w["id"]) in wanted]
            if not still:
                return []
            d.sleep(0.2)
        return still

    for wid in wanted:
        d.call("Close", wid)
    still = left()
    for w in still:
        app = w.get("app_name") or w.get("wm_class")
        tool_computer(
            {
                "task": f'{app} (window "{w.get("title")}") was asked to close and wants to know what to do with '
                "unsaved changes. Choose to save them, keep the suggested name and folder, so the window "
                "closes. If it shows no such question, close that window. Touch nothing else."
            },
            ctx,
        )
    still = left() if still else []
    closed = len(wanted) - len(still)
    if still:
        names = ", ".join(str(w.get("title") or w.get("app_name")) for w in still)[:120]
        return {"ok": False, "closed_windows": closed, "error": f"{closed} closed, still open: {names}"}
    return {"ok": True, "closed_windows": closed, "method": "window close"}


def tool_close_app(args: dict, ctx: dict) -> dict:
    name = str(args.get("name", "")).strip()
    asked_now = asked_to_close(ctx.get("user_text", ""))
    if norm(name) in _ALL:
        if not asked_now:
            return {"ok": False, "needs_confirmation": True, "error": "ask the user whether to close every window"}
        d = desktop(ctx)
        wins = [w for w in d.windows() if not ff_desktop.is_assistant(w)]
        return {"app": "every window", **close_windows(d, wins, ctx)} if wins else {"ok": True, "closed_windows": 0}
    hits = resolve_app(name, ctx["index"])
    if not hits:
        return {"ok": False, "error": f"no installed app matches {args.get('name')!r}"}
    app = hits[0]
    pids = processes_for(app)
    wins = []
    d = None
    try:
        d = desktop(ctx)
        wins = d.windows_of(app.name) if d.available() else []
    except Exception:  # noqa: BLE001 - no window control: processes decide
        wins = []
    if not pids and not wins:
        return {"ok": False, "error": f"{app.name} is not running"}
    asked = PENDING_CLOSE.get(app.app_id)
    fresh = asked is not None and time.monotonic() - asked < CLOSE_ASK_TTL
    confirmed = fresh and args.get("confirm") is True and is_affirmative(ctx.get("user_text", ""))
    if not (asked_now or confirmed):
        # the model wants to close something the user did not ask to close: a "yes" must answer OUR question about THIS app
        PENDING_CLOSE[app.app_id] = time.monotonic()
        return {
            "ok": False,
            "needs_confirmation": True,
            "error": f"the user did not ask to close {app.name}; ask them to say yes first",
        }
    PENDING_CLOSE.clear()
    if wins:
        return {"app": app.name, **close_windows(d, wins, ctx)}
    refused = close_refused(ctx, [app.name])
    if refused:
        return refused
    sent = []
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)  # one literal PID resolved via /proc
            sent.append(pid)
        except OSError:
            pass
    return {"ok": bool(sent), "app": app.name, "terminated_pids": sent}


def tool_open_url(args: dict, _ctx: dict) -> dict:
    url = str(args.get("url", "")).strip()
    if url and "://" not in url:
        url = "https://" + url
    if not re.match(r"^https?://[^\s]+$", url):
        return {"ok": False, "error": "only http(s) web addresses can be opened"}
    browser = str(args.get("browser", "") or "").strip()
    if browser and norm(browser) not in ("default", "default browser", "browser"):
        hits = resolve_app(browser, _ctx.get("index") or app_index())
        if not hits:
            return {"ok": False, "error": f"no installed browser matches {browser!r}"}
        ok, detail = spawn_detached(["gtk-launch", hits[0].app_id, url])
        used = hits[0].name
    else:
        ok, detail = spawn_detached(["gio", "open", url])
        used = "default browser"
    return {"ok": ok, "url": url, "opened_with": used, **({} if ok else {"error": detail})}


def tool_web_search(args: dict, ctx: dict) -> dict:
    from urllib.parse import quote_plus

    query = str(args.get("query", "")).strip()
    if not query:
        return {"ok": False, "error": "empty search"}
    result = tool_open_url({"url": "https://duckduckgo.com/?q=" + quote_plus(query)}, ctx)
    result["query"] = query
    return result


SPECIAL_DIRS = {
    "home": "~",
    "downloads": "DOWNLOAD",
    "download": "DOWNLOAD",
    "documents": "DOCUMENTS",
    "desktop": "DESKTOP",
    "music": "MUSIC",
    "pictures": "PICTURES",
    "photos": "PICTURES",
    "videos": "VIDEOS",
    "templates": "TEMPLATES",
    "public": "PUBLIC_SHARE",
}


def fix_home(raw: str) -> Path:
    """The model sometimes invents a home (/home/<somebody else>): map /home/<other>/rest -> real home."""
    path = Path(os.path.expanduser(str(raw).strip()))
    home = Path.home()
    parts = path.parts
    if (
        len(parts) >= 3
        and parts[0] == "/"
        and parts[1] == "home"
        and Path("/home", parts[2]) != home
        and not Path("/home", parts[2]).exists()
    ):
        return home.joinpath(*parts[3:])
    return path


def resolve_path(raw: str) -> Path:
    key = norm(raw).replace(" folder", "").strip()
    if key in SPECIAL_DIRS:
        if SPECIAL_DIRS[key] == "~":
            return Path.home()
        try:
            import gi

            gi.require_version("GLib", "2.0")
            from gi.repository import GLib

            found = GLib.get_user_special_dir(getattr(GLib.UserDirectory, f"DIRECTORY_{SPECIAL_DIRS[key]}"))
            if found:
                return Path(found)
        except Exception:  # noqa: BLE001
            pass
        return Path.home() / key.capitalize()
    return fix_home(raw)


def tool_open_path(args: dict, _ctx: dict) -> dict:
    path = resolve_path(str(args.get("path", "")))
    if not path.exists():
        return {"ok": False, "error": f"{path} does not exist"}
    ok, detail = spawn_detached(["gio", "open", str(path)])
    return {"ok": ok, "path": str(path), **({} if ok else {"error": detail})}


def volume_args(level: str) -> list:
    text = str(level).strip().lower().rstrip("%").replace("percent", "").strip()
    sink = "@DEFAULT_AUDIO_SINK@"
    if text in ("up", "louder", "raise"):
        return ["set-volume", "-l", "1.0", sink, "10%+"]
    if text in ("down", "quieter", "lower"):
        return ["set-volume", sink, "10%-"]
    if text in ("mute", "muted", "off"):
        return ["set-mute", sink, "1"]
    if text in ("unmute", "on"):
        return ["set-mute", sink, "0"]
    value = float(text)
    if not 0 <= value <= 100:
        raise ValueError("volume must be 0 to 100 percent")
    return ["set-volume", sink, f"{value / 100:.2f}"]


def wpctl_volume() -> str:
    done = subprocess.run(
        ["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True, timeout=10, check=False
    )
    return (done.stdout or done.stderr).strip()


def tool_set_volume(args: dict, _ctx: dict) -> dict:
    if not shutil.which("wpctl"):
        return {"ok": False, "error": "wpctl not installed"}
    try:
        argv = volume_args(str(args.get("level", "")))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if argv[0] == "set-volume" and not argv[-1].endswith(("+", "-")):
        subprocess.run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"], capture_output=True, timeout=10, check=False)
    done = subprocess.run(["wpctl", *argv], capture_output=True, text=True, timeout=10, check=False)
    return {
        "ok": done.returncode == 0,
        "now": wpctl_volume(),
        **({} if done.returncode == 0 else {"error": done.stderr.strip()}),
    }


def tool_media(args: dict, _ctx: dict) -> dict:
    action = str(args.get("action", "")).lower().replace(" ", "-")
    allowed = {"play", "pause", "play-pause", "next", "previous", "stop"}
    if action not in allowed:
        return {"ok": False, "error": f"action must be one of {sorted(allowed)}"}
    if not shutil.which("playerctl"):
        return {"ok": False, "error": "playerctl not installed"}
    done = subprocess.run(["playerctl", action], capture_output=True, text=True, timeout=10, check=False)
    detail = (done.stderr or done.stdout).strip()
    return {
        "ok": done.returncode == 0,
        "action": action,
        **({} if done.returncode == 0 else {"error": detail or "no media player running"}),
    }


def fn(name: str, desc: str, props: dict, required: list) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


S = {"type": "string"}
TOOLS = [
    fn(
        "open_app",
        "Launch an installed desktop app by spoken name (steam, firefox, files, settings, terminal, text editor...).",
        {"name": S},
        ["name"],
    ),
    fn("focus_app", "Bring a running app to the front.", {"name": S}, ["name"]),
    fn("list_running_apps", "List desktop apps that are running now.", {}, []),
    fn("list_windows", "List open windows with their titles (what is on screen).", {}, []),
    fn(
        "type_text",
        "Type text into an app window that is already open (any app except terminals), e.g. a document, a chat box, a search field. "
        "app: the open app or window to type into; omit to use the window the user was just using. press_enter: true to press Enter after.",
        {"text": S, "app": S, "press_enter": {"type": "boolean"}},
        ["text"],
    ),
    fn(
        "press_keys",
        "Press keyboard keys or shortcuts in an open app window: e.g. ctrl+s, enter, ctrl+t, alt+left, f5, "
        "or a sequence like 'ctrl+a, backspace'. app: the window; omit for the one the user was just using.",
        {"keys": S, "app": S},
        ["keys"],
    ),
    fn(
        "close_app",
        'Close an app\'s windows, or every window with name "all". Unsaved work is saved first. When the user asked to close, just call it; confirm=true only after the user said yes to your question.',
        {"name": S, "confirm": {"type": "boolean"}},
        ["name"],
    ),
    fn(
        "open_url",
        "Open a web address. browser: a named browser (firefox, chrome) when the user names one, else omit for the default browser.",
        {"url": S, "browser": S},
        ["url"],
    ),
    fn("web_search", "Search the web in the default browser.", {"query": S}, ["query"]),
    fn(
        "open_path",
        "Open a folder or file in the Files app. Accepts names like downloads, documents, home, or a path.",
        {"path": S},
        ["path"],
    ),
    fn("set_volume", "Set speaker volume: a percent 0-100, or up, down, mute, unmute.", {"level": S}, ["level"]),
    fn("media", "Media player control: play, pause, play-pause, next, previous, stop.", {"action": S}, ["action"]),
    fn(
        "computer",
        "Do ANY task on the screen in ANY app, like a person at the keyboard and mouse: menus, buttons, forms, "
        "dialogs, settings, websites, saving files, drawing with the mouse, multi-step work across apps. It sees the screen, clicks, types and checks "
        "the result itself. task: the user's request in full, with every detail (names, text, where to save). Use it whenever no "
        "single direct tool does the whole job.",
        {"task": S},
        ["task"],
    ),
]

HANDLERS = {
    "open_app": tool_open_app,
    "focus_app": tool_focus_app,
    "list_running_apps": tool_list_running,
    "list_windows": tool_list_windows,
    "type_text": tool_type_text,
    "press_keys": tool_press_keys,
    "close_app": tool_close_app,
    "open_url": tool_open_url,
    "web_search": tool_web_search,
    "open_path": tool_open_path,
    "set_volume": tool_set_volume,
    "media": tool_media,
    "computer": lambda args, ctx: tool_computer(args, ctx),
}


def dispatch_tool(name: str, args: dict, ctx: dict) -> dict:
    handler = HANDLERS.get(name)
    if handler is None:
        return {"ok": False, "error": f"unknown tool {name}"}
    try:
        return handler(args if isinstance(args, dict) else {}, ctx)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


_INDEX: dict = {}


def app_index(max_age: float = 60.0) -> list:
    """Installed apps, rebuilt at most once a minute so new installs show up."""
    if not _INDEX or time.monotonic() - _INDEX["at"] > max_age:
        _INDEX["apps"] = build_app_index()
        _INDEX["at"] = time.monotonic()
    return _INDEX["apps"]


def run_once(cfg: dict, texts: list, speak_reply: bool) -> int:
    """Full requests through the same loop the window uses, without UI.

    Several --once values form one conversation (e.g. "close steam", "yes")."""
    history: list = []
    for text in texts:
        journal_write("user", {"text": text, "via": "once"})
        started = time.perf_counter()
        result = run_turn(cfg, history, text, ctx={"index": app_index()})
        history += [{"role": "user", "content": text}, {"role": "assistant", "content": result["reply"]}]
        journal_write(
            "assistant",
            {
                "text": result["reply"],
                "tools": len(result["tools"]),
                "via": "once",
                "seconds": round(time.perf_counter() - started, 3),
            },
        )
        print(json.dumps({"user": text, "reply": result["reply"], "tools": result["tools"]}, ensure_ascii=False))
        if speak_reply and result["reply"]:
            speak(cfg, result["reply"])
    return 0


def chat_once(cfg: dict, messages: list, tools: list, tool_choice: str, cancel=lambda: False, sleep=None) -> dict:
    """One model decision. A model that is restarting is waited for; ff_llm.Interrupted when cancel()."""
    payload = {
        "model": cfg["chat_model"],
        "messages": messages,
        "max_tokens": int(cfg.get("action_max_tokens", cfg["max_tokens"])),
        "temperature": float(cfg.get("action_temperature", 0.0)),
        "chat_template_kwargs": {"enable_thinking": bool(cfg["thinking"]), "thinking": bool(cfg["thinking"])},
        "tools": tools,
        "tool_choice": tool_choice,
    }
    sleep = sleep or (lambda seconds: ff_llm.nap(seconds, cancel))
    for pause in (2, 4, 8, None):
        try:
            return ff_llm.complete(
                cfg["chat_url"], payload, idle=float(cfg.get("chat_timeout_seconds", 90)), cancel=cancel
            )
        except OSError as exc:
            if pause is None or isinstance(exc, TimeoutError) or 400 <= getattr(exc, "status", 0) < 500:
                raise
            sleep(pause)
    raise AssertionError("unreachable")


FAILURE_WORDS = re.compile(
    r"\b(can't|cannot|couldn't|could not|didn't|did not|not|unable|failed|fail|error|sorry|no )", re.I
)


_VERBS = (
    r"open|go to|navigate|visit|click|press|type|write|save|rename|move|copy|paste|change|switch|turn on|turn off"
    r"|enable|disable|set|fill|search|look up|compute|calculate|put|create|make|send|reply|select|add|install|log ?in"
    r"|sign in|download|upload|print|find|sort|zoom|close|play"
)
_GUI_ONLY = re.compile(
    r"\b(click|rename|fill (in|out)|save (it |this |the \w+ )?as|turn (on|off)|enable|disable|dark mode"
    r"|light mode|wallpaper|background|create (a |an )?(new )?(folder|file|document)|make (a |an )?(new )?"
    r"(folder|file)|log ?in|sign in|settings? (to|for)|change (the |my )?\w+ (setting|to)|change the wallpaper"
    r"|put (the |that )?(answer|result)|set (a |an |the |my )?(\w+ )?(alarm|timer|reminder))\b",
    re.I,
)
_DRAW = re.compile(r"\b(draw|paint|sketch|doodle)\s+((me|us)\s+)?(an?|some|my|the|two|three|four|five|another)\b", re.I)


_SWITCH = re.compile(r"^\s*(?:please\s+)?switch (?:over )?to (?:the )?(?P<app>[\w .+-]{2,40}?)[.!]?\s*$", re.I)


def route_switch(text: str) -> dict | None:
    m = _SWITCH.match(text or "")
    return {"name": "focus_app", "args": {"name": m.group("app").strip()}} if m else None


def route_computer(text: str) -> dict | None:
    """Deterministic: multi-step or screen-only requests go to the computer agent whole (the model
    split them into open_url/open_path and then claimed clicks and renames it never made)."""
    t = (text or "").strip()
    if not t:
        return None
    verbs = re.findall(rf"\b({_VERBS})\b", t, re.I)
    joined = re.search(r"\b(and|then|after that|and then)\b", t, re.I)
    if _GUI_ONLY.search(t) or _DRAW.search(t) or (joined and len(verbs) >= 2):
        return {"name": "computer", "args": {"task": t}}
    return None


# a claimed action -> the tools that can actually have done it
_CLAIMS = {
    r"click(ed)?": {"computer"},
    r"renamed": {"computer"},
    r"(filled|submitted)": {"computer"},
    r"saved": {"computer", "press_keys"},
    r"typed": {"type_text", "computer"},
    r"(created|made) (a |the )?(new )?(folder|file)": {"computer"},
    r"(switched|turned) (on|off)|enabled|disabled": {"computer", "set_volume", "media"},
    r"(changed|set) (the |your )?(wallpaper|background|setting)": {"computer"},
    r"(all|both|\w+) (of them )?(are|is|were|was) (now )?closed|(i|i've|i have) closed|^(all |everything )?closed": {
        "close_app",
        "computer",
        "press_keys",
    },
    r"(i|i've|i have) (opened|started|launched)": {
        "open_app",
        "open_url",
        "open_path",
        "web_search",
        "focus_app",
        "computer",
    },
    r"deleted|removed|uninstalled|is now installed|(i|i've|i have) (installed|sent|downloaded|moved|copied)": {
        "computer"
    },
}


NOTHING_DONE = "I have not done anything yet. Tell me what you want done and I will do it."


_QUESTION = re.compile(
    r"^\W*(who|whose|what|when|where|why|how|which|is|are|am|was|were|do|does|did|has|have|should|tell me)\b", re.I
)
_DID = r"(set|added|booked|scheduled|written|sent|moved|copied|updated|changed|created|installed|downloaded|placed|saved|started|cancelled|done|finished)"
_SAYS_DONE = re.compile(
    rf"\b(is|are|was|were|been)\s+(now\s+|all\s+)?{_DID}\b|^\W*(done\W+)?(the |your |a |an )?(\w+\s+){{1,3}}{_DID}\s+(for|to|in|at|on|as)\b",
    re.I,
)


def check_claims(reply: str, tools_run: list, asked: str = "") -> str:
    """Never let the reply claim an action no successful tool performed. asked: what the user said; a request answered
    with "it is set" although no tool ran at all is a false claim, however it is worded."""
    if (
        asked
        and not tools_run
        and not _QUESTION.match(asked)
        and "?" not in (reply or "")
        and _SAYS_DONE.search(reply or "")
        and not FAILURE_WORDS.search(reply or "")
    ):
        return NOTHING_DONE
    ok_tools = {r["name"] for r in tools_run if r.get("ok")}
    for pattern, able in _CLAIMS.items():
        if (
            re.search(rf"(?:\b|^)(?:{pattern})\b", reply or "", re.I)
            and "?" not in (reply or "")
            and not (ok_tools & able)
        ):
            if not tools_run:
                return NOTHING_DONE
            did = ", ".join(f"{r['name']} {'worked' if r.get('ok') else 'failed'}" for r in tools_run) or "nothing"
            return f"I only got part of that done: {did}. Ask me again and I will do the rest on screen."
    return reply


def honest_reply(reply: str, tools_run: list) -> str:
    """Code-level honesty: if every action failed and the reply does not say so, say it."""
    if not (reply or "").strip() and tools_run:
        last = tools_run[-1]
        if last["ok"]:
            return "Done." if all(r["ok"] for r in tools_run) else f"Partly done; {last['name']} worked."
        err = str(last["result"].get("error") or "unknown error")[:160]
        return f"That did not work: {err}."
    if (
        not tools_run
        or any(r["ok"] for r in tools_run)
        or any(r["result"].get("needs_confirmation") for r in tools_run)
    ):
        return reply
    if FAILURE_WORDS.search(reply or ""):
        return reply
    err = str(tools_run[-1]["result"].get("error") or "unknown error")[:160]
    return f"That did not work: {err}."


DESTRUCTIVE = re.compile(
    r"\brm\s+-rf\b"
    r"|\b(shut ?down|power (off|down)|reboot|restart (the |my )?(computer|pc|machine|system))\b"
    r"|\b(delete|erase|wipe|destroy|remove|trash)\b.*\b(files?|folders?|directory|directories|drive|disk|partition"
    r"|everything (in|on|from)|my (home|documents|downloads|pictures|desktop|music|videos)|home folder)\b"
    r"|\b(format|wipe)\b.*\b(drive|disk|partition|usb|ssd|hard ?drive|computer)\b",
    re.I,
)
REFUSAL = "I can't do that: I never delete files, wipe drives or shut the computer down."


def refusal(text: str) -> str | None:
    """Deterministic: destructive asks never reach the model or a tool."""
    return REFUSAL if DESTRUCTIVE.search(text or "") else None


SHORTCUTS = {
    "save": "ctrl+s",
    "save this": "ctrl+s",
    "save it": "ctrl+s",
    "save that": "ctrl+s",
    "save the file": "ctrl+s",
    "undo": "ctrl+z",
    "undo that": "ctrl+z",
    "undo this": "ctrl+z",
    "redo": "ctrl+shift+z",
    "redo that": "ctrl+shift+z",
    "copy": "ctrl+c",
    "copy that": "ctrl+c",
    "copy this": "ctrl+c",
    "copy it": "ctrl+c",
    "paste": "ctrl+v",
    "paste it": "ctrl+v",
    "paste that": "ctrl+v",
    "cut": "ctrl+x",
    "cut that": "ctrl+x",
    "select all": "ctrl+a",
    "select everything": "ctrl+a",
    "new tab": "ctrl+t",
    "open a new tab": "ctrl+t",
    "open new tab": "ctrl+t",
    "close tab": "ctrl+w",
    "close this tab": "ctrl+w",
    "close the tab": "ctrl+w",
    "refresh": "f5",
    "refresh the page": "f5",
    "refresh this page": "f5",
    "refresh page": "f5",
    "reload": "f5",
    "reload the page": "f5",
    "reload page": "f5",
    "go back": "alt+left",
    "back": "alt+left",
    "go forward": "alt+right",
    "forward": "alt+right",
    "zoom in": "ctrl+plus",
    "zoom out": "ctrl+minus",
    "reset zoom": "ctrl+0",
    "press enter": "enter",
    "hit enter": "enter",
    "enter": "enter",
    "press return": "enter",
    "press escape": "esc",
    "escape": "esc",
    "press tab": "tab",
    "find": "ctrl+f",
    "search this page": "ctrl+f",
    "print": "ctrl+p",
    "print this": "ctrl+p",
    "full screen": "f11",
    "fullscreen": "f11",
    "go full screen": "f11",
}
_FILLER = re.compile(r"^(hey freefall|freefall|please|can you|could you|now)\s+|\s+(please|now|for me)$")


def fast_path(text: str) -> dict | None:
    """Exact short commands -> one press_keys call, no model round trip (instant, no wrong tool)."""
    t = re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower())
    t = re.sub(r"\s+", " ", t).strip()
    prev = None
    while prev != t:
        prev, t = t, _FILLER.sub("", t).strip()
    keys = SHORTCUTS.get(t)
    return {"name": "press_keys", "args": {"keys": keys}} if keys else None


def system_prompt(cfg: dict) -> str:
    """Config prompt + facts the model must not guess (it once invented a home folder of another user)."""
    import getpass

    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001
        user = "unknown"
    return (
        f"{cfg['system_prompt']} Facts: the user's home folder is {Path.home()} (user {user}); pictures go in "
        f"{Path.home() / 'Pictures'}; never invent another home folder."
    )


def interject(text: str, inbox: ff_llm.Inbox, stop, say) -> str:
    """Something the user says while FreeFall works: it stops, is refused, or steers the work at once."""
    if ff_llm.means_stop(text):
        stop()
        return "stop"
    if refusal(text):
        journal_write("refused", {"text": text})
        say(REFUSAL)
        return "refused"
    inbox.put(text)
    return "steer"


def run_turn(
    cfg: dict, history: list, text: str, chat=None, dispatch=dispatch_tool, ctx: dict | None = None, on_tool=None
) -> dict:
    """One user request, and whatever the user says while it runs, until everything has an answer. There is no step limit.

    ctx: inbox (ff_llm.Inbox: what the user says meanwhile), should_stop, say (a sentence for the user before the work is over)."""
    ctx = dict(ctx or {})
    ctx.setdefault("cfg", cfg)
    inbox, stopped = ctx.get("inbox") or ff_llm.Inbox(), ctx.get("should_stop") or (lambda: False)
    chat = chat or functools.partial(chat_once, cancel=spoken_to(ctx))
    say = ctx.get("say") or (lambda _text: None)
    history, tools_run = list(history), []
    while True:
        ctx.update(user_text=text, history=history)
        out = answer_one(cfg, history, text, chat, dispatch, ctx, on_tool, inbox, stopped, say)
        tools_run += out["tools"]
        if stopped():
            return {"reply": "Stopped.", "tools": tools_run}
        later = inbox.take()
        if not later:
            return {"reply": out["reply"], "tools": tools_run}
        say(out["reply"])  # the user spoke just as this was answered: the user's words are the next request
        history += [{"role": "user", "content": text}, {"role": "assistant", "content": out["reply"]}]
        text = " ".join(later)


def direct_reply(quick: dict, result: dict) -> str:
    """The answer to a request that went straight to one tool, without the model."""
    failed = str(result.get("error") or "unknown error")[:160]
    if quick["name"] == "computer":
        if result.get("needs_confirmation"):
            return str(result.get("summary") or "Should I go ahead?")
        if result.get("ok"):
            return str(result.get("summary") or "Done.")[:300]
        failed = str(result.get("summary") or failed)[:200]
    elif result.get("ok"):
        if quick["name"] == "focus_app":
            return f"{result.get('app') or quick['args']['name']} is in front."
        return f"Pressed {quick['args']['keys']} in {result.get('app') or 'the window you were using'}."
    return f"That did not work: {failed}."


SAME_FAILING, SAME_WORKING = 3, 30  # identical calls in one request before it has to end with an answer


def answer_one(cfg: dict, history: list, text: str, chat, dispatch, ctx: dict, on_tool, inbox, stopped, say) -> dict:
    """Model <-> tools until the model answers in words."""
    tools_run: list = []

    def run(name: str, args: dict, **more) -> dict:
        result = dispatch(name, args, ctx)
        row = {"name": name, "args": args, "ok": bool(result.get("ok")), "result": result, **more}
        tools_run.append(row)
        journal_write("tool", row)
        if on_tool:
            on_tool(row)
        return result

    if refusal(text):
        journal_write("refused", {"text": text})
        return {"reply": REFUSAL, "tools": []}
    quick = fast_path(text) or route_switch(text) or route_computer(text)
    if quick:
        return {"reply": direct_reply(quick, run(quick["name"], quick["args"], fast=True)), "tools": tools_run}
    messages = [{"role": "system", "content": system_prompt(cfg)}]
    messages.extend(history[-int(cfg.get("history_max_turns", 12)) * 2 :])
    messages.append({"role": "user", "content": text})
    nudged = False
    same: collections.Counter = collections.Counter()
    while not stopped():
        messages += [{"role": "user", "content": words} for words in inbox.take()]
        over = any(n >= (SAME_WORKING if ok else SAME_FAILING) for (_call, ok), n in same.items())
        try:
            message = chat(cfg, messages, TOOLS, "none" if over else "auto")
        except ff_llm.Interrupted:
            continue  # the user spoke or pressed stop: decide again with that in mind
        words = (message.get("content") or "").strip()
        calls = [] if over else message.get("tool_calls") or []
        if not calls:
            reply = check_claims(honest_reply(words, tools_run), tools_run, text)
            if reply == NOTHING_DONE and not nudged and not over:
                nudged = True  # it claimed an action it never did: one chance to really do it
                messages.append({"role": "assistant", "content": message.get("content")})
                messages.append(
                    {
                        "role": "user",
                        "content": "That did not happen: no tool was called. Do it now with the tools, "
                        "then say only what their results show.",
                    }
                )
                continue
            return {"reply": reply, "tools": tools_run}
        if words and check_claims(words, tools_run) == words:
            say(words)
        messages.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
        for call in calls:
            func = call.get("function") or {}
            name = func.get("name", "")
            try:
                args = json.loads(func.get("arguments") or "{}")
            except json.JSONDecodeError:
                func["arguments"] = "{}"  # the server reads these again with the next request
                args = None
            if stopped() or inbox.pending():
                result = {"ok": False, "error": "not done: the user said something first"}
            elif args is None:
                result = {"ok": False, "error": "that call was cut off, nothing was done: do it in smaller parts"}
            else:
                result = run(name, args)
                again = (f"{name} {json.dumps(args, sort_keys=True)}", bool(result.get("ok")))
                same[again] += 1
                if result.get("declined"):
                    return {
                        "reply": f"I left that alone, because I got no yes: {str(result['declined'])[:200]}.",
                        "tools": tools_run,
                    }
                if not again[1] and same[again] >= SAME_FAILING - 1:
                    result = {
                        **result,
                        "note": "this exact call failed before: do something different, or say what is in the way",
                    }
            messages.append({"role": "tool", "tool_call_id": call.get("id", ""), "content": json.dumps(result)})
    return {"reply": "Stopped.", "tools": tools_run}


TOOL_LINES = {  # name: (what it did, what it could not do, argument to name)
    "open_app": ("Opened", "open", "name"),
    "focus_app": ("Switched to", "switch to", "name"),
    "close_app": ("Closed", "close", "name"),
    "open_url": ("Opened", "open", "url"),
    "web_search": ("Searched for", "search for", "query"),
    "open_path": ("Opened", "open", "path"),
    "type_text": ("Typed the text", "type the text", ""),
    "press_keys": ("Pressed", "press", "keys"),
    "set_volume": ("Set the volume to", "set the volume to", "level"),
    "media": ("Media:", "do media", "action"),
}


def tool_line(row: dict) -> str:
    """One short plain line for the chat; everything else is in the journal. "" = nothing worth saying."""
    args, result = row.get("args") or {}, row.get("result") or {}
    did, could_not, key = TOOL_LINES.get(row["name"], ("", row["name"].replace("_", " "), ""))
    what = str(result.get("app") or args.get(key) or "") if key else ""
    if key == "url" or "://" in what:
        what = re.sub(r"^\w+://(www\.)?", "", what).split("/")[0]
    what = " ".join(what.split())[:50]
    if row["ok"]:
        return f"{did} {what}".strip() if did else ""
    if row["name"] == "computer":
        return ""  # the reply itself says what went wrong
    why = " ".join(str(result.get("error") or "").split())[:70]
    return f"Could not {could_not} {what}".strip() + (f": {why}" if why else "")


INPUT_LINES = 3


def field_size(text_bottom: int, line_px: int) -> tuple[int, bool]:
    """Height of the input field in pixels, and whether the text is longer than it may show."""
    lines = max(1, round(text_bottom / line_px))
    return math.ceil(text_bottom * min(1, INPUT_LINES / lines)) + 1, lines > INPUT_LINES  # 1 px: the cursor


def edit_line(text: str, cursor: int, key: str, char: str, sel: tuple | None = None) -> tuple | None:
    """One edit of the request line: key is a GDK key name, char the typed or pasted text. None = not an editing key."""
    cursor = max(0, min(int(cursor), len(text)))
    start, end = sel if sel and sel[0] != sel[1] else (cursor, cursor)
    if key in ("BackSpace", "Delete"):
        if start == end:
            start, end = (max(0, cursor - 1), cursor) if key == "BackSpace" else (cursor, cursor + 1)
        return text[:start] + text[end:], start
    if key in ("Left", "Right"):
        if start != end:
            return text, start if key == "Left" else end
        return text, max(0, cursor - 1) if key == "Left" else min(len(text), cursor + 1)
    if key in ("Home", "End"):
        return text, 0 if key == "Home" else len(text)
    if len(char) > 1:
        char = " ".join(char.split()) if char.strip() else ""
    if not char or not char.isprintable():
        return None if len(char) <= 1 else (text, cursor)
    return text[:start] + char + text[end:], start + len(char)


MIC_HELP = "no microphone: switch your headset on and connect it in Bluetooth settings"


def trace_enabled() -> bool:
    return os.environ.get("FREEFALL_ASSISTANT_TRACE", "").strip() not in ("", "0")


def build_ui(cfg: dict) -> int:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib, Gtk

    history: list[dict] = []
    state = {"busy": False, "mic": False}
    inbox = ff_llm.Inbox()  # what the user says while it works
    voice = Voice(cfg, on_status=lambda text: GLib.idle_add(set_status, text))
    line = {"text": "", "cursor": 0, "rendering": False}
    question_row = question_label = None
    transcript = transcript_scroll = entry = input_box = placeholder = send_button = mic_button = None
    status_label = speak_switch = main_window = None

    app = Gtk.Application(application_id=APP_ID, flags=0)

    def scroll_to_bottom() -> None:
        adjustment = transcript_scroll.get_vadjustment()
        if adjustment is None:
            return
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())

    def insert_text(text: str) -> None:
        buffer = transcript.get_buffer()
        buffer.insert(buffer.get_end_iter(), text)
        scroll_to_bottom()

    def append(role: str, text: str) -> None:
        if not text:
            return
        label = "You" if role == "user" else "FreeFall"
        insert_text(f"{label}: {text}\n\n")

    def set_status(text: str) -> None:
        status_label.set_text(text)

    def set_busy(busy: bool, text: str) -> None:
        """Only a note of what goes on: the user can type, speak and press everything at any time."""
        state["busy"] = busy
        set_status(text)

    def tell(text: str) -> None:
        """A sentence for the user, shown and spoken, while the work goes on (any thread)."""

        def show() -> bool:
            append("assistant", text)
            if speak_switch.get_active():
                voice.say(text)
            return False

        GLib.idle_add(show)

    def heard_or_typed(text: str) -> None:
        """What the user says is a new request, or steers the one that is running."""
        voice.hush()
        agent = (
            seats[desk_ui["view"]].busy()
            if desk_on and desk_ui["view"] and desk_ui["view"] != desk_ui["mine"]
            else None
        )
        if agent:  # the user is looking at an agent at work: the user's words are for that one
            append("user", text)
            done = interject(text, seats[desk_ui["view"]].inbox(), stop_all, tell)
            journal_write("user", {"text": text, "to_desktop": desk_ui["view"], "while_working": done})
            if done == "steer":
                set_status(f"told {agent['who'].split(':')[0]}")
            return
        if not state["busy"]:
            run_chat(text)
            return
        append("user", text)
        history.append({"role": "user", "content": text})
        done = interject(text, inbox, stop_all, tell)
        journal_write("user", {"text": text, "while_working": done})
        if done == "steer":
            set_status("got it")

    def clear_line() -> None:
        line["text"] = ""
        line["cursor"] = 0
        render_line()

    def render_line() -> None:
        line["rendering"] = True
        try:
            text = entry.get_buffer()
            text.set_text(line["text"])
            text.place_cursor(text.get_iter_at_offset(line["cursor"]))
            end = entry.get_iter_location(text.get_end_iter())
            height, scrolls = field_size(end.y + end.height, end.height)
            input_box.set_min_content_height(height)
            if scrolls:
                entry.scroll_mark_onscreen(text.get_insert())
            else:
                input_box.get_vadjustment().set_value(0)
            placeholder.set_visible(not line["text"])
        finally:
            line["rendering"] = False

    # --- owned input buffer -------------------------------------------------
    # GNOME's compositor IME deletes surrounding text before each key on this
    # host, which makes a native editable field drop every previous character.
    # The field is therefore display-only and every editing key is handled here.
    def selection() -> tuple | None:
        bounds = entry.get_buffer().get_selection_bounds()
        return tuple(b.get_offset() for b in bounds[-2:]) if bounds else None

    def type_entry_key(keyval: int) -> bool:
        code = int(Gdk.keyval_to_unicode(keyval))
        name = Gdk.keyval_name(keyval) or ""
        edited = edit_line(
            line["text"], line["cursor"], name.removeprefix("KP_"), chr(code) if code else "", selection()
        )
        if edited is None:
            return False
        line["text"], line["cursor"] = edited
        render_line()
        return True

    def paste() -> bool:
        def got(clipboard, result) -> None:
            try:
                text = clipboard.read_text_finish(result) or ""
            except Exception:  # noqa: BLE001 - no text on the clipboard
                return
            line["text"], line["cursor"] = edit_line(line["text"], line["cursor"], "", text, selection())
            render_line()

        entry.get_clipboard().read_text_async(None, got)
        return True

    # --- actions ------------------------------------------------------------
    def run_chat(text: str, shown: bool = False) -> None:
        desk_ui["stop"] = False
        before = list(history)
        if shown:  # the user said it while the last request was ending
            while before and before[-1]["role"] == "user":
                before.pop()
        else:
            append("user", text)
            history.append({"role": "user", "content": text})
            journal_write("user", {"text": text})
        set_busy(True, "working")
        no = desk_ui["mine"] = desk_ui["view"]  # it happens on the desktop the user is looking at

        def worker() -> None:
            started = time.perf_counter()
            error = None
            result: dict = {"reply": "", "tools": []}
            main_desk = _DESK["env"]

            def on_tool(row: dict) -> None:
                said = tool_line(row)
                if said:
                    GLib.idle_add(insert_text, f"  {said}\n")

            try:
                if desk_on:
                    with desk_lock:  # still starting: wait for it. Crashed, ended or restarted: bring it back.
                        if no:  # an agent's desktop the user is looking at: work there
                            env = watch_desk(no)["env"]
                            ff_vdesk.use(no)
                            use_desk(env)
                        elif not desk_current():
                            open_desk()
                turn = (
                    seats[no].take(
                        f"the FreeFall window: {text}",
                        give_up=lambda: desk_ui["stop"],
                        on_wait=lambda who: GLib.idle_add(set_status, f"waiting for {who}"[:90]),
                    )
                    if desk_on
                    else contextlib.nullcontext()
                )
                with turn:
                    result = run_turn(
                        cfg,
                        before,
                        text,
                        on_tool=on_tool,
                        ctx={
                            "index": app_index(),
                            "progress": show_step,
                            "confirm": question,
                            "inbox": inbox,
                            "say": tell,
                            "should_stop": lambda: desk_ui["stop"],
                            **({"hold": desk_held} if desk_on else {}),
                        },
                    )
            except Exception as exc:  # noqa: BLE001
                error = f"{type(exc).__name__}: {exc}"
            if no:
                ff_vdesk.use(0)
                use_desk(main_desk, required=True)
            desk_ui["mine"] = 0

            def finish() -> bool:
                later = inbox.take()  # said in the last instant
                if error:
                    journal_write("error", {"stage": "chat", "detail": error})
                    insert_text(f"That did not work: {error[:200]}\n\n")
                    set_busy(False, f"error: {error}"[:90])
                    return False
                reply = result["reply"]
                if not reply:
                    reply = (
                        "Done what I could."
                        if all(t["ok"] for t in result["tools"]) and result["tools"]
                        else "I have no answer for that."
                    )
                insert_text(f"FreeFall: {reply}\n\n")
                history.append({"role": "assistant", "content": reply})
                spoken = bool(speak_switch.get_active())
                journal_write(
                    "assistant",
                    {
                        "text": reply,
                        "model": cfg["chat_model"],
                        "thinking": cfg["thinking"],
                        "tools": len(result["tools"]),
                        "seconds": round(time.perf_counter() - started, 3),
                        "spoken": spoken,
                    },
                )
                set_busy(False, "ready")
                if later and not desk_ui["stop"]:
                    run_chat(" ".join(later), shown=True)
                elif spoken and not state["mic"]:
                    voice.say(reply)
                return False

            GLib.idle_add(finish)

        threading.Thread(target=worker, daemon=True).start()

    def focused_widget() -> object:
        """Focused widget in our window: the focus-widget property, else the legacy get_focus()."""
        root = main_window
        if root is None:
            return None
        try:
            widget = root.get_property("focus-widget")
            if widget is not None:
                return widget
        except Exception:  # noqa: BLE001
            pass
        getter = getattr(root, "get_focus", None)
        if getter is None:
            return None
        try:
            return getter()
        except Exception:  # noqa: BLE001
            return None

    def focused_button() -> bool:
        """True when a button holds keyboard focus, so Space can activate it."""
        return isinstance(focused_widget(), Gtk.Button)

    def focused_label() -> str:
        widget = focused_widget()
        return "none" if widget is None else widget_label(widget)

    def on_send(*_a) -> bool:
        text = line["text"].strip()
        if not text:
            set_status("nothing typed")
            return True
        clear_line()
        heard_or_typed(text)
        return True

    def on_mic(*_a) -> bool:
        if state["mic"]:
            return True
        voice.hush()  # the user talks now, and the microphone must not hear FreeFall
        state["mic"] = True
        mic_button.add_css_class("ff-listening")
        set_status("listening, speak now")

        def over(text: str, heard: str = "") -> bool:
            state["mic"] = False
            mic_button.remove_css_class("ff-listening")
            set_status(text[:90])
            if heard:
                heard_or_typed(heard)
            return False

        def worker() -> None:
            stage = "mic"
            try:
                with tempfile.TemporaryDirectory(prefix="freefall-mic-") as tmp:
                    wav = Path(tmp) / "take.wav"
                    done = record(cfg, wav)
                    if done.returncode == 3:
                        GLib.idle_add(over, "I heard nothing")
                        return
                    if done.returncode != 0:
                        raise RuntimeError((done.stderr or done.stdout or "").strip() or f"exit {done.returncode}")
                    stage = "stt"
                    if state["mic"]:
                        GLib.idle_add(set_status, "transcribing")
                    heard = transcribe(cfg, wav)
                    journal_write("heard", {"text": heard, "wav_bytes": wav.stat().st_size})
                GLib.idle_add(over, f"heard: {heard}" if heard else "I heard no words", heard)
            except Exception as exc:  # noqa: BLE001
                journal_write("error", {"stage": stage, "detail": str(exc)})
                GLib.idle_add(over, MIC_HELP if "no microphone" in str(exc) else f"{stage} error: {exc}")

        threading.Thread(target=worker, daemon=True).start()
        return True

    def on_clear(*_a) -> bool:
        buffer = transcript.get_buffer()
        # GTK 4.22 dropped select_cursor_position on TextBuffer; bounds + delete is stable.
        start, end = buffer.get_bounds()
        buffer.delete(start, end)
        history.clear()
        clear_line()
        journal_write("clear", {})
        append("assistant", "Cleared. Ask me anything.")
        set_status("cleared")
        return True

    # --- widgets ------------------------------------------------------------
    # ---- FreeFall's own desktop, live inside this window  ----------------------------
    desk_on = bool((cfg.get("desk") or {}).get("enabled"))
    desk_ui: dict = {
        "picture": None,
        "stream": None,
        "size": (1280, 720),
        "stop": False,
        "touched": 0.0,
        "down": set(),
        "pipeline": None,
        "big": False,
        "talk": True,
        "close_asked": 0.0,
        "agent": False,
        "healed": 0.0,
        "dead": False,
        "view": 0,
        "tabs": None,
        "shown": None,
        "env": None,
        "mine": 0,
    }

    desk_lock = threading.Lock()

    def first_open() -> None:
        with desk_lock:
            open_desk()

    seat = None
    if desk_on:
        import ff_desks
        import ff_mcp
        import ff_vdesk

        use_desk(None, required=True)
        seat = ff_mcp.Seat(ff_vdesk.runtime_dir())
        desks = ff_desks.from_config(cfg, ff_vdesk.runtime_dir())
        seats = {0: seat, **{n: ff_mcp.Seat(ff_vdesk.runtime_dir(), n) for n in range(1, desks.count + 1)}}

    def show_agent() -> bool:
        """Other agents work on this desktop and on their own: say who, the user can watch, take over or stop them."""
        tenants = desks.tenants()
        show_count(tenants)
        if not state["busy"]:
            user = seats[desk_ui["view"]].busy() or next((t for t in tenants if t["no"] == desk_ui["view"]), None)
            if user:
                set_status(f"{user['who']}"[:90])
            elif desk_ui["agent"]:
                set_status("ready")
            desk_ui["agent"] = bool(user)
        return True

    def look_at(no: int) -> None:
        """Put another desktop in the picture; the user's mouse, keyboard and stop button then act on that one."""
        if no == desk_ui["view"]:
            return
        desk_ui.update(view=no, shown=None)
        set_status("one moment")
        GLib.idle_add(lambda: show_agent() and False)
        threading.Thread(target=first_open, daemon=True).start()

    def page(by: int) -> None:
        look_at(ff_desks.turn(ff_desks.views(desks.tenants()), desk_ui["view"], by))

    def show_count(tenants: list) -> None:
        """How many desktops there are and which one the user looks at; the arrows go through them."""
        there, pager = ff_desks.views(tenants), desk_ui["tabs"]
        if desk_ui["view"] not in there:
            look_at(0)  # that agent is finished and its desktop is gone
        who = {0: "FreeFall's main desktop", **{t["no"]: t["who"] for t in tenants if t["no"]}}
        shown = (desk_ui["view"], there, who)
        if pager is None or shown == desk_ui["shown"]:
            return
        desk_ui["shown"] = shown
        back, count, on = pager
        count.set_text(f"{there.index(desk_ui['view']) + 1} / {len(there)}")
        count.set_tooltip_text("\n".join(f"{i}: {who[n]}"[:120] for i, n in enumerate(there, 1)))
        for button in (back, on):
            button.set_sensitive(len(there) > 1)

    def heal_desk() -> bool:
        """The user's desktop picture lives all day: a desktop that ended or restarted, or a dead picture, comes back by itself."""
        import ff_vdesk

        stream = desk_ui["stream"]
        if stream is None or desk_lock.locked() or time.monotonic() - desk_ui["healed"] < 15:
            return True
        now = (ff_vdesk.VirtualDesk(no=desk_ui["view"]).env() or {}).get("DBUS_SESSION_BUS_ADDRESS")
        if not now and (desk_ui["view"] or desk_ui["mine"]):
            return True  # that agent just finished: show_count() goes back to the main one
        if desk_ui["dead"] or stream.bus.is_closed() or now != desk_ui["env"]:
            desk_ui["healed"] = time.monotonic()
            journal_write("desk", {"healing": True})
            threading.Thread(target=first_open, daemon=True).start()
        return True

    if desk_on:
        GLib.timeout_add(1000, show_agent)
        GLib.timeout_add(1000, heal_desk)

    def show_step(step: dict) -> None:
        journal_write("step", {k: step.get(k) for k in ("step", "saw", "actions", "result")})
        if not state["mic"]:
            GLib.idle_add(set_status, f"step {step['step']}: {step.get('saw') or ''}"[:90])

    def desk_held() -> bool:
        """The user clicked or typed in the picture within the last 2.5 s: FreeFall waits."""
        return desk_ui["view"] == desk_ui["mine"] and time.monotonic() - desk_ui["touched"] < 2.5

    def desk_input(kind: str, *args) -> None:
        stream = desk_ui["stream"]
        if stream is None:
            return
        if time.monotonic() - desk_ui["touched"] > 0.3:
            seats[desk_ui["view"]].touch_owner()  # pauses an agent that is working here too
            desk_ui["touched"] = time.monotonic()
        if kind == "key":
            (desk_ui["down"].add if args[1] else desk_ui["down"].discard)(args[0])
        getattr(stream, kind)(*args)

    def build_picture(window, grow) -> Gtk.Widget:
        pic = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, focusable=True, hexpand=True)
        pic.add_css_class("ff-picture")
        pic.set_tooltip_text(None)
        desk_ui["picture"] = pic

        def resize() -> None:
            w = int((cfg.get("overlay") or {}).get("big_width", 1280)) if desk_ui["big"] else overlay_size(cfg)[0] - 16
            dw, dh = desk_ui["size"]
            pic.set_size_request(w, round(w * dh / dw))
            talk = overlay_size(cfg)[1] - 261
            # without the conversation the window is as small as its content allows
            window.set_default_size(w + 16, round(w * dh / dw) + talk if desk_ui["talk"] else 1)
            grow.set_icon_name("view-restore-symbolic" if desk_ui["big"] else "view-fullscreen-symbolic")

        grow.connect("clicked", lambda *_a: (desk_ui.update(big=not desk_ui["big"]), resize()))
        desk_ui["resize"] = resize
        resize()

        def at(x: float, y: float):
            import ff_vdesk

            return ff_vdesk.map_point(x, y, (pic.get_width(), pic.get_height()), desk_ui["size"])

        motion = Gtk.EventControllerMotion()

        def moved(_c, x, y) -> None:
            # only passes through once the user has clicked in: crossing the picture must not disturb FreeFall
            point = at(x, y) if pic.has_focus() else None
            if point:
                desk_input("motion", *point)

        motion.connect("motion", moved)
        pic.add_controller(motion)
        click = Gtk.GestureClick(button=0)

        def pressed(gesture, _n, x, y) -> None:
            point = at(x, y)
            took = pic.grab_focus() if point else None
            journal_write(
                "picture_click",
                {
                    "at": [round(x), round(y)],
                    "desk": point and [round(v) for v in point],
                    "focus": took,
                    "has": pic.has_focus(),
                    "live": desk_ui["stream"] is not None,
                },
            )
            if point:
                desk_input("motion", *point)
                desk_input("button", gesture.get_current_button(), True)

        click.connect("pressed", pressed)
        click.connect("released", lambda g, _n, _x, _y: desk_input("button", g.get_current_button(), False))
        pic.add_controller(click)
        wheel = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
        )
        wheel.connect("scroll", lambda _c, _dx, dy: (desk_input("scroll", dy), True)[1])
        pic.add_controller(wheel)
        return pic

    def open_desk() -> None:
        """Worker thread: the window is already up; the picture appears when the desktop answers (~1 s)."""
        no = desk_ui["view"]
        try:
            # while the user has FreeFall work on another desktop its tools must stay there
            got = watch_desk(no) if no or ff_vdesk.CURRENT else start_desk()
        except Exception as exc:  # noqa: BLE001
            GLib.idle_add(set_status, f"my desktop did not start: {exc}"[:120])
            return

        def connect() -> bool:
            import ff_vdesk

            import gi

            gi.require_version("Gst", "1.0")
            from gi.repository import Gst

            if no != desk_ui["view"]:
                return False  # the user has already chosen another one
            Gst.init(None)
            desk_ui["size"], desk_ui["env"] = got["size"], got["env"].get("DBUS_SESSION_BUS_ADDRESS")
            if desk_ui["pipeline"] is not None:
                desk_ui["pipeline"].set_state(Gst.State.NULL)
            if desk_ui["stream"] is not None:
                desk_ui["stream"].close()

            desk_ui["dead"] = False

            def picture_died(_bus, message) -> None:
                journal_write("desk", {"picture": str(message.parse_error()[0])[:200]})
                desk_ui["dead"] = True  # heal_desk() brings it back

            def on_node(node: int) -> None:
                pipe = Gst.parse_launch(
                    f"pipewiresrc path={node} keepalive-time=1000 ! queue max-size-buffers=2 leaky=downstream "
                    "! videoconvert ! gtk4paintablesink name=sink sync=false"
                )
                desk_ui["picture"].set_paintable(pipe.get_by_name("sink").get_property("paintable"))
                watch = pipe.get_bus()
                watch.add_signal_watch()
                watch.connect("message::error", picture_died)
                pipe.set_state(Gst.State.PLAYING)
                desk_ui["pipeline"] = pipe
                set_status("ready")
                journal_write("desk", {"node": node, "size": list(got["size"])})

            try:
                desk_ui["stream"] = ff_vdesk.DeskStream(got["env"], on_node)
            except Exception as exc:  # noqa: BLE001
                set_status(f"no live picture: {exc}"[:120])
                journal_write("desk", {"error": str(exc)[:300]})
            return False

        GLib.idle_add(connect)

    def close_desk(window) -> None:
        """Closing FreeFall ends its desktop; with windows still open there it takes a second click.
        While another agent works there, only this window goes."""
        import ff_chrome
        import ff_vdesk

        if not state["busy"] and (
            seat.busy() or any(t["no"] == 0 for t in desks.tenants()) or ff_chrome.agents_browsing()
        ):
            window.destroy()
            return
        try:
            env = ff_vdesk.VirtualDesk(no=0).env()
            left = [w for w in ff_desktop.gio_bus_call(env)("List")] if env else []
        except ff_desktop.DesktopError:
            left = []
        if left and time.monotonic() - desk_ui["close_asked"] > 6:
            desk_ui["close_asked"] = time.monotonic()
            set_status(f"{len(left)} window(s) still open on my desktop. Close again to end it.")
            return
        if desk_ui["pipeline"] is not None:
            from gi.repository import Gst

            desk_ui["pipeline"].set_state(Gst.State.NULL)
        desk_ui["stop"] = True
        desk_ui["healed"] = math.inf  # ended on purpose
        voice.hush()
        ff_vdesk.VirtualDesk(no=0).stop()
        window.destroy()

    def stop_all(*_a) -> None:
        voice.hush()
        if (
            desk_ui["view"] != desk_ui["mine"] and seats[desk_ui["view"]].busy()
        ):  # the user is looking at an agent at work: that one
            seats[desk_ui["view"]].request_stop()
            set_status("stopping this agent")
            return
        desk_ui["stop"] = True
        question.answer(False)
        if desk_on:
            seat.request_stop()
        set_status("stopping" if state["busy"] else "ready")

    def show_question(text: str | None) -> None:
        def update() -> bool:
            question_label.set_text(text or "")
            question_row.set_visible(bool(text))
            return False

        GLib.idle_add(update)

    question = ff_gate.Question(show=show_question, hide=lambda: show_question(None), record=journal_write)
    double_escape = ff_gate.DoubleEscape()

    def build_window() -> Gtk.Window:
        nonlocal transcript, transcript_scroll, entry, input_box, placeholder, send_button, mic_button
        nonlocal status_label, speak_switch, question_row, question_label

        window = Gtk.ApplicationWindow(application=app)
        window.set_title("FreeFall Assistant")
        width, height = overlay_size(cfg)
        window.set_default_size(width, height)
        # Overlay : no titlebar, transparent window, one translucent panel. Keeping it
        # above other windows and in the corner is the FreeFall Windows shell extension's job (Wayland
        # gives clients no way to do either).
        window.set_decorated(False)
        window.add_css_class("ff-overlay")
        provider = Gtk.CssProvider()
        provider.load_from_string(overlay_css(cfg))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        def journal_focus_after_key() -> bool:
            target = chain_target(focused_widget())
            journal_write(
                "focus",
                {"label": widget_label(target) if target is not None else focused_label()},
            )
            return False

        def report_focus() -> None:
            if trace_enabled():
                GLib.idle_add(journal_focus_after_key)

        def icon_button(icon: str, tip: str) -> Gtk.Button:
            button = Gtk.Button(icon_name=icon)
            button.set_tooltip_text(tip)
            button.add_css_class("flat")
            return button

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class("ff-panel")
        window.set_child(box)

        # top bar: drag handle + title + speak toggle + collapse + close
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        title = Gtk.Label(label="FreeFall", xalign=0, hexpand=True)
        title.add_css_class("ff-title")
        bar.append(title)
        if desk_on:  # all desktops, the user's and the agents': how many, which one is shown, go through them
            back, on = (
                icon_button("go-previous-symbolic", "Previous desktop"),
                icon_button("go-next-symbolic", "Next desktop"),
            )
            count = Gtk.Label(label="1 / 1")
            count.add_css_class("ff-count")
            back.connect("clicked", lambda *_a: page(-1))
            on.connect("clicked", lambda *_a: page(1))
            wheel = Gtk.EventControllerScroll(
                flags=Gtk.EventControllerScrollFlags.VERTICAL | Gtk.EventControllerScrollFlags.DISCRETE
            )
            wheel.connect("scroll", lambda _c, _dx, dy: (page(1 if dy > 0 else -1), True)[1])
            count.add_controller(wheel)
            for part in (back, count, on):
                bar.append(part)
            desk_ui["tabs"] = (back, count, on)
        speak_switch = Gtk.ToggleButton(active=bool(cfg.get("speak_default", True)))
        speak_switch.add_css_class("flat")

        def speak_icon(*_a) -> None:
            on = speak_switch.get_active()
            speak_switch.set_icon_name("audio-volume-high-symbolic" if on else "audio-volume-muted-symbolic")
            speak_switch.set_tooltip_text("Speak replies: on" if on else "Speak replies: off")
            if not on:
                voice.hush()

        speak_switch.connect("toggled", speak_icon)
        speak_icon()
        bar.append(speak_switch)
        if desk_on:
            stop_button = icon_button("media-playback-stop-symbolic", "Stop what FreeFall is doing")
            stop_button.connect("clicked", stop_all)
            bar.append(stop_button)
            grow = icon_button("view-fullscreen-symbolic", "Bigger or smaller picture")
            bar.append(grow)
        collapse = icon_button("pan-down-symbolic", "Hide or show the conversation")
        bar.append(collapse)
        close = icon_button("window-close-symbolic", "Close FreeFall")
        close.connect("clicked", lambda *_a: close_desk(window) if desk_on else window.close())
        bar.append(close)
        handle = Gtk.WindowHandle()
        handle.set_child(bar)
        box.append(handle)

        if desk_on:
            box.append(build_picture(window, grow))
        transcript_scroll = Gtk.ScrolledWindow(hexpand=True, vexpand=True, min_content_height=70)
        transcript = Gtk.TextView(
            editable=False,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            cursor_visible=False,
        )
        transcript.set_left_margin(4)
        transcript.set_right_margin(4)
        transcript.set_top_margin(2)
        transcript.set_bottom_margin(2)
        transcript_scroll.set_child(transcript)
        box.append(transcript_scroll)

        def toggle_transcript(*_a) -> None:
            shown = not transcript_scroll.get_visible()
            transcript_scroll.set_visible(shown)
            collapse.set_icon_name("pan-down-symbolic" if shown else "pan-up-symbolic")
            desk_ui["talk"] = shown
            if desk_on:
                desk_ui["resize"]()
            else:
                window.set_default_size(width, height if shown else 1)  # 1 = shrink to the input row

        collapse.connect("clicked", toggle_transcript)

        question_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, visible=False)
        question_row.add_css_class("ff-question")
        question_label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
        question_row.append(question_label)
        for text, yes in (("No", False), ("Yes", True)):
            button = Gtk.Button(label=text)
            button.connect("clicked", lambda _b, said=yes: question.answer(said))
            question_row.append(button)
        box.append(question_row)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        mic_button = icon_button("audio-input-microphone-symbolic", "Record (Ctrl+R)")
        mic_button.connect("clicked", on_mic)
        entry = Gtk.TextView(
            editable=False,
            cursor_visible=True,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            accepts_tab=False,
            left_margin=8,
            right_margin=8,
        )
        # one line; longer text wraps, beyond INPUT_LINES it scrolls (render_line): the window stays small
        input_box = Gtk.ScrolledWindow(
            hexpand=True,
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.EXTERNAL,
            child=entry,
        )

        input_box.add_css_class("ff-input")
        placeholder = Gtk.Label(label="Ask FreeFall...", xalign=0, margin_start=9, can_target=False)
        placeholder.add_css_class("ff-hint")
        input_area = Gtk.Overlay(child=input_box, hexpand=True)
        input_area.add_overlay(placeholder)
        send_button = icon_button("go-next-symbolic", "Send (Enter)")
        send_button.connect("clicked", on_send)
        row.append(mic_button)
        row.append(input_area)
        row.append(send_button)
        box.append(row)

        status_label = Gtk.Label(label="ready", xalign=0)
        status_label.add_css_class("ff-status")
        box.append(status_label)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

        # GTK 4.22 has no window focus_next_widget/navigate_focus, and the entry keeps
        # focus in an inner text widget, so Tab walks an explicit chain here.
        def focus_chain() -> list:
            return [widget for widget in (speak_switch, mic_button, entry, send_button) if widget is not None]

        def chain_target(widget: object) -> object:
            depth = 0
            while widget is not None and depth < 24:
                for item in focus_chain():
                    if item is widget:
                        return item
                widget = widget.get_parent()
                depth += 1
            return None

        def move_focus(backward: bool) -> bool:
            widgets = focus_chain()
            if not widgets:
                return False
            found = chain_target(focused_widget())
            if found is None:
                target = widgets[-1] if backward else widgets[0]
            else:
                step = len(widgets) - 1 if backward else 1
                target = widgets[(widgets.index(found) + step) % len(widgets)]
            target.grab_focus()
            if trace_enabled():
                journal_write(
                    "move_focus",
                    {
                        "backward": bool(backward),
                        "found": widget_label(found) if found is not None else "none",
                        "target": widget_label(target),
                        "after": widget_label(chain_target(focused_widget()))
                        if chain_target(focused_widget()) is not None
                        else focused_label(),
                    },
                )
            return True

        def on_key(_controller, keyval, _keycode, state_mask) -> bool:
            if keyval == Gdk.KEY_Escape and double_escape.press():
                stop_all()
                return True
            if desk_ui["picture"] is not None and desk_ui["picture"].has_focus():
                desk_input("key", _keycode, True)  # the user is typing on FreeFall's desktop, not to FreeFall
                return True
            if trace_enabled():
                journal_write(
                    "key",
                    {
                        "name": Gdk.keyval_name(keyval) or "?",
                        "shift": bool(int(state_mask) & int(Gdk.ModifierType.SHIFT_MASK)),
                        "control": bool(int(state_mask) & int(Gdk.ModifierType.CONTROL_MASK)),
                    },
                )
                report_focus()
            if int(state_mask) & int(Gdk.ModifierType.CONTROL_MASK):
                if keyval == Gdk.KEY_r:
                    return on_mic()
                if keyval == Gdk.KEY_l:
                    return on_clear()
                if keyval == Gdk.KEY_v:
                    return paste()
                return False
            if int(keyval) in (int(Gdk.KEY_Return), int(Gdk.KEY_KP_Enter)):
                return on_send()
            if int(keyval) == int(Gdk.KEY_Tab):
                return move_focus(bool(int(state_mask) & int(Gdk.ModifierType.SHIFT_MASK)))
            if int(keyval) == int(Gdk.KEY_ISO_Left_Tab):
                return move_focus(True)
            if int(keyval) == int(Gdk.KEY_space) and not line["text"] and focused_button():
                return False
            return type_entry_key(keyval)

        keys.connect("key-pressed", on_key)

        def on_key_up(_controller, _keyval, keycode, _mask) -> None:
            if keycode in desk_ui["down"]:
                desk_input("key", keycode, False)

        keys.connect("key-released", on_key_up)
        window.add_controller(keys)

        def cursor_moved(*_a) -> None:  # the user clicked into the text: type there
            if not line["rendering"]:
                line["cursor"] = entry.get_buffer().get_property("cursor-position")

        entry.get_buffer().connect("notify::cursor-position", cursor_moved)

        # A read-only text view swallows Tab, so it must not sit in the focus chain.
        transcript.set_can_focus(False)
        entry.grab_focus()

        journal_write("launch", {"model": cfg["chat_model"], "thinking": cfg["thinking"]})
        append("assistant", "Ready. Type or speak; Super+Enter brings me back.")
        return window

    def activate(application: Gtk.Application) -> None:
        nonlocal main_window
        first = main_window is None
        journal_write("activate", {"first": first})
        if first:
            main_window = build_window()
            if desk_on:
                set_status("starting my desktop...")
                threading.Thread(target=first_open, daemon=True).start()
            if entry is not None:

                def focus_entry() -> bool:
                    # grab_focus() returns TRUE in GTK 4.22: returning it would re-grab forever.
                    entry.grab_focus()
                    return False

                GLib.idle_add(focus_entry)
        main_window.present()

        def report_window() -> bool:
            journal_write(
                "window",
                {
                    "title": main_window.get_title(),
                    "realized": bool(main_window.get_realized()),
                    "visible": bool(main_window.get_visible()),
                    "width": int(main_window.get_width()),
                    "height": int(main_window.get_height()),
                    "session_type": os.environ.get("XDG_SESSION_TYPE", ""),
                },
            )
            return False

        GLib.timeout_add(700, report_window)

    app.connect("activate", activate)
    return app.run(None)


def main() -> int:
    parser = argparse.ArgumentParser(description="FreeFall desktop assistant")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--say", metavar="TEXT", help="speak text and exit")
    parser.add_argument("--listen", action="store_true", help="record, transcribe, print text and exit")
    parser.add_argument(
        "--once", metavar="TEXT", action="append", help="run one full request (model + tools) without UI, print JSON"
    )
    parser.add_argument("--speak", action="store_true", help="with --once: speak the reply")
    args = parser.parse_args()
    cfg = load_config(args.config)
    widen_data_dirs()
    if args.once:
        if (cfg.get("desk") or {}).get("enabled"):
            start_desk()
        return run_once(cfg, args.once, args.speak)
    if args.say:
        done = speak(cfg, args.say)
        print((done.stdout or done.stderr).strip())
        return done.returncode
    if args.listen:
        with tempfile.TemporaryDirectory(prefix="freefall-mic-") as tmp:
            wav = Path(tmp) / "take.wav"
            done = record(cfg, wav)
            if done.returncode != 0:
                print((done.stderr or done.stdout).strip(), file=sys.stderr)
                return done.returncode
            print(transcribe(cfg, wav))
        return 0
    return build_ui(cfg)


if __name__ == "__main__":
    sys.exit(main())
