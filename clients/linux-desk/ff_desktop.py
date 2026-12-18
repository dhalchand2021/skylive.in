"""Desktop control for the FreeFall Assistant on GNOME Wayland.

Windows: the FreeFall Windows shell extension (app/share/gnome-shell/freefall-windows)
exports org.freefall.Windows on the session bus: List() -> JSON, Activate(t), Close(t), Minimize(t).
GNOME Wayland gives ordinary clients no other way to list, raise or close another app's window.

Keyboard: ydotool through the freefall-ydotoold user service (socket $XDG_RUNTIME_DIR/.ydotool_socket).
Keys land in whatever window has focus, so every input call first focuses the target window through the
extension and RE-READS the window list to prove the focus moved; without the extension nothing is typed.
Terminals are never typed into (the assistant has no shell, by design).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time

BUS_NAME = "org.freefall.Windows"
OBJ_PATH = "/org/freefall/Windows"


class DesktopError(Exception):
    """A desktop action that could not be done; the message is safe to show the user."""


# evdev keycodes (linux/input-event-codes.h), US layout
_LETTERS = (
    dict(zip("qwertyuiop", range(16, 26))) | dict(zip("asdfghjkl", range(30, 39))) | dict(zip("zxcvbnm", range(44, 51)))
)
_DIGITS = {str(d): 2 + (d - 1) % 10 for d in range(1, 11)} | {"0": 11}
KEYCODES: dict[str, int] = {
    **_LETTERS,
    **{k: v for k, v in _DIGITS.items() if len(k) == 1},
    "ctrl": 29,
    "control": 29,
    "shift": 42,
    "alt": 56,
    "super": 125,
    "meta": 125,
    "win": 125,
    "enter": 28,
    "return": 28,
    "tab": 15,
    "esc": 1,
    "escape": 1,
    "backspace": 14,
    "delete": 111,
    "del": 111,
    "space": 57,
    "up": 103,
    "down": 108,
    "left": 105,
    "right": 106,
    "home": 102,
    "end": 107,
    "pageup": 104,
    "pagedown": 109,
    "insert": 110,
    "minus": 12,
    "equal": 13,
    "plus": 13,
    "comma": 51,
    "period": 52,
    "dot": 52,
    "slash": 53,
    "grave": 41,
    "`": 41,
    "f1": 59,
    "f2": 60,
    "f3": 61,
    "f4": 62,
    "f5": 63,
    "f6": 64,
    "f7": 65,
    "f8": 66,
    "f9": 67,
    "f10": 68,
    "f11": 87,
    "f12": 88,
}
BLOCKED = [{29, 56, 111}, {29, 56, 14}, {125, 38}]  # ctrl+alt+del, ctrl+alt+backspace, super+l (lock)
TERMINAL_HINTS = (
    "terminal",
    "ptyxis",
    "kgx",
    "console",
    "konsole",
    "xterm",
    "alacritty",
    "kitty",
    "tilix",
    "terminator",
    "wezterm",
    "foot",
    "guake",
    "tilda",
)
ASSISTANT_HINTS = ("freefall-assistant", "com.freefall.assistant", "freefall assistant")


def parse_combo(spec: str) -> list[int]:
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise DesktopError("no key given")
    codes = []
    for part in parts:
        if part not in KEYCODES:
            raise DesktopError(f"unknown key {part!r}")
        codes.append(KEYCODES[part])
    if set(codes) in [b for b in BLOCKED] or any(b <= set(codes) for b in BLOCKED):
        raise DesktopError(f"{spec} is blocked (it would lock or reset the session)")
    return codes


def parse_keys(spec: str) -> list[list[int]]:
    """'ctrl+a, backspace' -> [[29, 30], [14]]"""
    combos = [c for c in re.split(r"[,;]|\s+then\s+", spec) if c.strip()]
    if not combos or len(combos) > 12:
        raise DesktopError("give 1 to 12 key presses")
    return [parse_combo(c) for c in combos]


def combo_events(codes: list[int]) -> list[str]:
    return [f"{c}:1" for c in codes] + [f"{c}:0" for c in reversed(codes)]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def is_terminal(win: dict) -> bool:
    hay = _norm(" ".join(str(win.get(k, "")) for k in ("wm_class", "app_id", "app_name")))
    return any(h in hay for h in TERMINAL_HINTS)


def is_assistant(win: dict) -> bool:
    hay = " ".join(str(win.get(k, "")) for k in ("wm_class", "app_id", "title")).lower()
    return any(h in hay for h in ASSISTANT_HINTS)


# ---- real backends --------------------------------------------------------------------------------------

SIGNATURES = {
    "Activate": "t",
    "Close": "t",
    "Minimize": "t",
    "Screenshot": "s",
    "Click": "dduu",
    "ClickHolding": "dduuau",
    "Move": "dd",
    "Drag": "dddd",
    "Path": "a(dd)",
    "Scroll": "ddi",
    "TypeText": "s",
    "Keys": "au",
}

# X keysyms for the extension's Keys(au) (layout-independent; letters/digits are their ASCII codes)
KEYSYMS = {
    "ctrl": 0xFFE3,
    "shift": 0xFFE1,
    "alt": 0xFFE9,
    "super": 0xFFEB,
    "enter": 0xFF0D,
    "tab": 0xFF09,
    "esc": 0xFF1B,
    "backspace": 0xFF08,
    "delete": 0xFFFF,
    "space": 0x20,
    "up": 0xFF52,
    "down": 0xFF54,
    "left": 0xFF51,
    "right": 0xFF53,
    "home": 0xFF50,
    "end": 0xFF57,
    "pageup": 0xFF55,
    "pagedown": 0xFF56,
    "insert": 0xFF63,
    "minus": 0x2D,
    "equal": 0x3D,
    "plus": 0x2B,
    "comma": 0x2C,
    "period": 0x2E,
    "slash": 0x2F,
    "grave": 0x60,
    **{f"f{i}": 0xFFBD + i for i in range(1, 13)},
}


ALIASES = {
    "control": "ctrl",
    "meta": "super",
    "win": "super",
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "dot": "period",
}


def combo_keysyms(spec: str) -> list[list[int]]:
    """'ctrl+s, enter' -> [[ctrl, s], [enter]] as keysyms; blocked combos refused like parse_keys."""
    parse_keys(spec)  # validation + BLOCKED + count limits, one source of truth
    out = []
    for combo in [c.strip().lower() for c in re.split(r"[,;]|\s+then\s+", spec) if c.strip()]:
        syms = []
        for part in combo.replace(" ", "").split("+"):
            name = ALIASES.get(part, part)
            if name in KEYSYMS:
                syms.append(KEYSYMS[name])
            elif len(name) == 1 and name.isascii() and name.isprintable():
                syms.append(ord(name))
            else:
                raise DesktopError(f"unknown key {part!r}")
        out.append(syms)
    return out


NOT_LOADED = ("ServiceUnknown", "was not provided", "NameHasNoOwner", "UnknownMethod", "UnknownObject")


def friendly_bus_error(message: str) -> str:
    """Extension missing, or an older version without the method -> the one thing that fixes it."""
    if any(k in message for k in NOT_LOADED):
        return "window control is not active yet (log out and back in once)"
    return f"window control failed: {message.split(': ', 1)[-1][:200]}"


def gio_bus_call(env: dict | None = None):
    """A call(method, *args) bound to the desktop session bus (works from ssh/--once too)."""
    import gi

    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    env = env or os.environ
    addr = (
        env.get("DBUS_SESSION_BUS_ADDRESS") or f"unix:path={env.get('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')}/bus"
    )
    state: dict = {}

    def conn():
        if "c" not in state:
            flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
            state["c"] = Gio.DBusConnection.new_for_address_sync(addr, flags, None, None)
        return state["c"]

    def call(method: str, *args):
        sig = SIGNATURES.get(method, "")
        if method in ("Activate", "Close", "Minimize"):
            args = (int(args[0]),)
        params = GLib.Variant(f"({sig})", tuple(args)) if sig else None
        try:
            res = conn().call_sync(
                BUS_NAME, OBJ_PATH, BUS_NAME, method, params, None, Gio.DBusCallFlags.NO_AUTO_START, 15000, None
            )
        except GLib.Error as exc:
            raise DesktopError(friendly_bus_error(str(exc.message))) from exc
        value = res.unpack()[0]
        return json.loads(value) if method in ("List", "Geometry", "Pointer") else value

    return call


class Ydotool:
    def __init__(self, env: dict | None = None, binary: str = "/usr/bin/ydotool"):
        env = dict(env or os.environ)
        runtime = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        env.setdefault("YDOTOOL_SOCKET", os.path.join(runtime, ".ydotool_socket"))
        self.env, self.binary = env, binary

    def _run(self, argv: list, stdin: str | None = None) -> None:
        if not os.path.exists(self.env["YDOTOOL_SOCKET"]):
            raise DesktopError("keyboard control is off (freefall-ydotoold service not running)")
        done = subprocess.run(
            [self.binary, *argv], input=stdin, env=self.env, capture_output=True, text=True, timeout=60, check=False
        )
        if done.returncode != 0:
            raise DesktopError(f"ydotool failed: {(done.stderr or done.stdout).strip()[:200]}")

    def type_text(self, text: str) -> None:
        self._run(
            ["type", "--key-delay", "6", "--key-hold", "6", "--file", "-"], stdin=text
        )  # stdin: no escapes, no option parsing

    def keycodes(self, codes: list[str]) -> None:
        self._run(["key", "--key-delay", "12", *codes])


# ---- the API the assistant calls -----------------------------------------------------------------------


class Desktop:
    def __init__(self, call=None, ydotool=None, env: dict | None = None, sleep=time.sleep):
        self.env = env
        self._call = call
        self._ydo = ydotool
        self.sleep = sleep

    @property
    def call(self):
        if self._call is None:
            self._call = gio_bus_call(self.env)
        return self._call

    @property
    def ydo(self):
        if self._ydo is None:
            self._ydo = Ydotool(self.env)
        return self._ydo

    def _ext_keys(self) -> bool:
        """Extension v3 types inside ITS shell. ydotool is a kernel keyboard: it would type into the owner's desktop."""
        return int(self.call("Version")) >= 3

    def _type(self, text: str) -> None:
        self.call("TypeText", text) if self._ext_keys() else self.ydo.type_text(text)

    def _press(self, spec: str) -> None:
        if self._ext_keys():
            for syms in combo_keysyms(spec):
                self.call("Keys", syms)
        else:
            for codes in parse_keys(spec):
                self.ydo.keycodes(combo_events(codes))

    def available(self) -> bool:
        try:
            return bool(self.call("Version"))
        except Exception:  # noqa: BLE001 - "not available" is the answer, not a crash
            return False

    def windows(self) -> list[dict]:
        wins = self.call("List")
        return wins if isinstance(wins, list) else []

    def find(self, query: str) -> list[dict]:
        q = _norm(query)
        if not q:
            return []
        q_words = set(q.split())
        scored = []
        for w in self.windows():
            if is_assistant(w):
                continue
            name, cls, app_id, title = (_norm(w.get(k, "")) for k in ("app_name", "wm_class", "app_id", "title"))
            if q in (name, cls) or q == app_id.replace(" desktop", ""):
                score = 3
            elif q in name or q in cls or q in app_id or name and name in q:
                score = 2
            elif q in title or q_words <= set(title.split()):
                score = 1
            else:
                continue
            scored.append((score, bool(w.get("focus")), w))
        scored.sort(key=lambda t: (-t[0], not t[1]))
        return [w for _s, _f, w in scored]

    def last_used(self) -> dict | None:
        """The window the user touched most recently before talking to the assistant."""
        others = [w for w in self.windows() if not is_assistant(w) and not w.get("minimized")]
        others.sort(key=lambda w: int(w.get("user_time") or 0))  # stable: equal times keep stacking order
        return others[-1] if others else None

    def focused(self) -> dict | None:
        return next((w for w in self.windows() if w.get("focus")), None)

    def focus(self, win: dict) -> dict:
        if not self.call("Activate", win["id"]):
            raise DesktopError(f"the window {win.get('title')!r} is gone")
        for _ in range(10):
            self.sleep(0.1)
            cur = self.focused()
            if cur and cur.get("id") == win["id"]:
                return cur
        raise DesktopError(f"could not bring {win.get('app_name') or win.get('title')} to the front")

    def _target(self, app: str | None) -> dict:
        if not self.available():
            raise DesktopError("window control is not active yet (log out and back in once)")
        win = (self.find(app) or [None])[0] if app else self.last_used()
        if win is None:
            raise DesktopError(f"no open window matches {app!r}" if app else "no other window is open")
        if is_terminal(win):
            raise DesktopError("I don't type into terminals")
        return self.focus(win)

    def type_into(self, app: str | None, text: str, enter: bool = False) -> dict:
        if not text or len(text) > 4000:
            raise DesktopError("text must be 1 to 4000 characters")
        if not text.isascii():
            raise DesktopError("I can only type plain English letters, digits and punctuation for now")
        win = self._target(app)
        self._type(text)
        if enter:
            self._press("enter")
        return {"app": win.get("app_name") or win.get("wm_class"), "title": win.get("title"), "typed": len(text)}

    def keys_into(self, app: str | None, spec: str) -> dict:
        parse_keys(spec)  # refuse a bad or blocked combo before focus moves
        win = self._target(app)
        self._press(spec)
        return {"app": win.get("app_name") or win.get("wm_class"), "title": win.get("title"), "keys": spec}

    def close_app(self, app: str) -> list[str]:
        """Ask every window of the app to close (the app may still ask to save). Returns window ids."""
        return [w["id"] for w in self.windows_of(app) if self.call("Close", w["id"])]

    def windows_of(self, app: str) -> list[dict]:
        """Every window of the best matching app."""
        wins = self.find(app)
        if not wins:
            return []
        first = wins[0]
        key = (first.get("app_id") or first.get("wm_class"), first.get("pid"))
        return [w for w in wins if (w.get("app_id") or w.get("wm_class"), w.get("pid")) == key]
