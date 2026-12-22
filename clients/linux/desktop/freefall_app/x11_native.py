"""Native X11 helpers (ctypes libX11 + libXext + xdotool) for Linux."""

from __future__ import annotations

import ctypes
import ctypes.util
import shutil
import subprocess
import threading
import time
from typing import Callable


class XRectangle(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_short),
        ("y", ctypes.c_short),
        ("width", ctypes.c_ushort),
        ("height", ctypes.c_ushort),
    ]


_SHAPE_SET = 0
_SHAPE_INPUT = 2
_UNSORTED = 0


class _X11Lib:
    def __init__(self) -> None:
        self.x11 = None
        self.xext = None
        self.display = None
        try:
            x11_name = ctypes.util.find_library("X11") or "libX11.so.6"
            xext_name = ctypes.util.find_library("Xext") or "libXext.so.6"
            self.x11 = ctypes.CDLL(x11_name)
            self.xext = ctypes.CDLL(xext_name)

            self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
            self.x11.XOpenDisplay.restype = ctypes.c_void_p
            self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
            self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
            self.x11.XQueryPointer.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_ulong),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_int),
                ctypes.POINTER(ctypes.c_uint),
            ]
            self.x11.XQueryPointer.restype = ctypes.c_int
            self.x11.XQueryKeymap.argtypes = [ctypes.c_void_p, ctypes.c_char * 32]
            self.x11.XQueryKeymap.restype = ctypes.c_int
            self.x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            self.x11.XKeysymToKeycode.restype = ctypes.c_ubyte
            self.x11.XFlush.argtypes = [ctypes.c_void_p]

            self.xext.XShapeCombineRectangles.argtypes = [
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.POINTER(XRectangle),
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
            ]
        except Exception:
            self.x11 = None
            self.xext = None

    def ensure_display(self) -> ctypes.c_void_p | None:
        if self.x11 is None:
            return None
        if self.display is None:
            self.display = self.x11.XOpenDisplay(None)
        return self.display


_XLIB = _X11Lib()


def get_pointer_pos() -> tuple[float, float]:
    dpy = _XLIB.ensure_display()
    if not dpy:
        return (200.0, 200.0)
    root = _XLIB.x11.XDefaultRootWindow(dpy)
    r_ret = ctypes.c_ulong()
    c_ret = ctypes.c_ulong()
    rx = ctypes.c_int()
    ry = ctypes.c_int()
    wx = ctypes.c_int()
    wy = ctypes.c_int()
    mask = ctypes.c_uint()
    ok = _XLIB.x11.XQueryPointer(
        dpy,
        root,
        ctypes.byref(r_ret),
        ctypes.byref(c_ret),
        ctypes.byref(rx),
        ctypes.byref(ry),
        ctypes.byref(wx),
        ctypes.byref(wy),
        ctypes.byref(mask),
    )
    if ok:
        return (float(rx.value), float(ry.value))
    return (200.0, 200.0)


def set_click_through_regions(win_id: int, rects: list[tuple[int, int, int, int]]) -> None:
    """Restrict X11 ShapeInput of `win_id` to `rects` (empty = 100% click-through)."""
    dpy = _XLIB.ensure_display()
    if not dpy or _XLIB.xext is None or not win_id:
        return
    try:
        if not rects:
            empty = (XRectangle * 0)()
            _XLIB.xext.XShapeCombineRectangles(
                dpy, ctypes.c_ulong(win_id), _SHAPE_INPUT, 0, 0, empty, 0, _SHAPE_SET, _UNSORTED
            )
        else:
            arr = (XRectangle * len(rects))(
                *[XRectangle(int(x), int(y), max(1, int(w)), max(1, int(h))) for (x, y, w, h) in rects]
            )
            _XLIB.xext.XShapeCombineRectangles(
                dpy, ctypes.c_ulong(win_id), _SHAPE_INPUT, 0, 0, arr, len(rects), _SHAPE_SET, _UNSORTED
            )
        _XLIB.x11.XFlush(dpy)
    except Exception:
        pass


class GlobalHotkeyMonitor:
    """Polls XQueryKeymap for Esc-twice (stop) and Ctrl+Space (talk)."""

    XK_ESCAPE = 0xFF1B
    XK_SPACE = 0x0020
    XK_CONTROL_L = 0xFFE3
    XK_CONTROL_R = 0xFFE4

    def __init__(
        self,
        on_stop: Callable[[], None] | None = None,
        on_talk_down: Callable[[], None] | None = None,
        on_talk_up: Callable[[], None] | None = None,
    ) -> None:
        self.on_stop = on_stop
        self.on_talk_down = on_talk_down
        self.on_talk_up = on_talk_up
        self._stop_flag = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop_flag.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_flag.set()
        if self._thread is not None:
            self._thread.join(timeout=0.5)
            self._thread = None

    @staticmethod
    def _is_down(keymap: ctypes.Array, keycode: int) -> bool:
        if keycode <= 0 or keycode >= 256:
            return False
        return bool(keymap[keycode >> 3] & (1 << (keycode & 7)))

    def _run(self) -> None:
        if _XLIB.x11 is None:
            return
        dpy = _XLIB.x11.XOpenDisplay(None)
        if not dpy:
            return
        kc_esc = _XLIB.x11.XKeysymToKeycode(dpy, self.XK_ESCAPE)
        kc_space = _XLIB.x11.XKeysymToKeycode(dpy, self.XK_SPACE)
        kc_ctrl_l = _XLIB.x11.XKeysymToKeycode(dpy, self.XK_CONTROL_L)
        kc_ctrl_r = _XLIB.x11.XKeysymToKeycode(dpy, self.XK_CONTROL_R)

        keymap = (ctypes.c_char * 32)()
        prev_esc = False
        last_esc_time = 0.0
        talk_active = False

        while not self._stop_flag.is_set():
            _XLIB.x11.XQueryKeymap(dpy, keymap)
            raw = bytes(keymap)
            esc = bool(kc_esc and (raw[kc_esc >> 3] & (1 << (kc_esc & 7))))
            if esc and not prev_esc:
                now = time.monotonic()
                if now - last_esc_time <= 1.0:
                    last_esc_time = 0.0
                    if self.on_stop:
                        self.on_stop()
                else:
                    last_esc_time = now
            prev_esc = esc

            ctrl = bool(
                (kc_ctrl_l and (raw[kc_ctrl_l >> 3] & (1 << (kc_ctrl_l & 7))))
                or (kc_ctrl_r and (raw[kc_ctrl_r >> 3] & (1 << (kc_ctrl_r & 7))))
            )
            space = bool(kc_space and (raw[kc_space >> 3] & (1 << (kc_space & 7))))
            combo = ctrl and space
            if combo and not talk_active:
                talk_active = True
                if self.on_talk_down:
                    self.on_talk_down()
            elif not combo and talk_active:
                talk_active = False
                if self.on_talk_up:
                    self.on_talk_up()

            time.sleep(0.025)


def _xdotool(*args: str) -> bool:
    if not shutil.which("xdotool"):
        return False
    try:
        result = subprocess.run(
            ["xdotool", *args],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=20 if args[0] == "type" else 5,
        )
        return result.returncode == 0 and not result.stderr.strip()
    except Exception:
        return False


def send_move(x: int, y: int) -> bool:
    # --sync waits for a change, which can hang when already at the target.
    if not _xdotool("mousemove", str(int(x)), str(int(y))):
        return False
    px, py = get_pointer_pos()
    return abs(px - int(x)) <= 1 and abs(py - int(y)) <= 1


def send_click(x: int, y: int, button: int = 1, count: int = 1) -> bool:
    if not send_move(x, y):
        return False
    return _xdotool("click", "--repeat", str(count), str(button))


def send_type(text: str) -> bool:
    return bool(text) and _xdotool("type", "--clearmodifiers", "--delay", "5", "--", text)


def _map_key_combo(combo: str) -> str:
    parts = [p.strip().lower() for p in combo.replace("+", " ").split() if p.strip()]
    aliases = {
        "cmd": "Super_L",
        "super": "Super_L",
        "win": "Super_L",
        "windows": "Super_L",
        "meta": "Super_L",
        "ctrl": "Control_L",
        "control": "Control_L",
        "alt": "Alt_L",
        "option": "Alt_L",
        "shift": "Shift_L",
        "return": "Return",
        "backspace": "BackSpace",
        "pageup": "Prior",
        "pagedown": "Next",
        "enter": "Return",
        "esc": "Escape",
        "escape": "Escape",
        "tab": "Tab",
        "space": "space",
        "delete": "Delete",
        "up": "Up",
        "down": "Down",
        "left": "Left",
        "right": "Right",
        "home": "Home",
        "end": "End",
    }
    return "+".join(aliases.get(p, p) for p in parts)


def send_key(combo: str) -> bool:
    return bool(combo.strip()) and _xdotool("key", "--clearmodifiers", _map_key_combo(combo))


def send_key_down(combo: str) -> bool:
    return _xdotool("keydown", _map_key_combo(combo))


def send_key_up(combo: str) -> bool:
    return _xdotool("keyup", _map_key_combo(combo))


def send_drag(x1: int, y1: int, x2: int, y2: int, button: int = 1) -> bool:
    if not send_move(x1, y1) or not send_mouse_down(None, None, button):
        return False
    try:
        moved = send_move(x2, y2)
    finally:
        released = send_mouse_up(None, None, button)
    return moved and released


def send_mouse_down(x, y, button=1):
    if x is not None and y is not None and not send_move(x, y):
        return False
    return _xdotool("mousedown", str(button))


def send_mouse_up(x, y, button=1):
    moved = x is None or y is None or send_move(x, y)
    return _xdotool("mouseup", str(button)) and moved


def _launch(argv):
    try:
        proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return proc.wait(timeout=0.65) == 0
    except subprocess.TimeoutExpired:
        return True  # started, not evidence of a visible window
    except OSError:
        return False


def open_app_or_url(target: str) -> bool:
    """Open a Linux application, file, or URL."""
    import os
    from pathlib import Path

    t = target.strip().strip('"').strip("'")
    if not t:
        return False
    if t.startswith(("http://", "https://", "mailto:", "file://")) or os.path.exists(os.path.expanduser(t)):
        arg = os.path.expanduser(t) if not t.startswith(("http://", "https://", "mailto:", "file://")) else t
        return _launch(["xdg-open", arg])

    low = " ".join(t.lower().split())
    if low in (
        "browser",
        "web browser",
        "default browser",
        "chrome browser",
        "chrome",
        "google chrome",
        "google-chrome",
    ):
        chrome = Path.home() / "Desktop/opt/google/chrome/google-chrome"
        if low in ("browser", "web browser", "default browser") and shutil.which("x-www-browser"):
            return _launch(["x-www-browser", "about:blank"])
        for candidate in ("google-chrome", "google-chrome-stable", str(chrome), "chromium", "firefox"):
            if shutil.which(candidate):
                return _launch([candidate, "--new-window", "about:blank"])
        return False
    aliases = {
        "vs code": "code",
        "vscode": "code",
        "visual studio code": "code",
        "chrome": "google-chrome",
        "google chrome": "google-chrome",
        "firefox": "firefox",
        "terminal": "x-terminal-emulator",
        "files": "xdg-open",
        "file manager": "xdg-open",
        "calculator": "gnome-calculator",
        "settings": "gnome-control-center",
    }
    exe = aliases.get(low, low.replace(" ", "-"))
    if exe == "xdg-open":
        return _launch(["xdg-open", str(Path.home())])
    if shutil.which(exe):
        return _launch([exe])
    if shutil.which(low):
        return _launch([low])
    # Search .desktop files
    for d in (Path("/usr/share/applications"), Path.home() / ".local/share/applications"):
        if not d.exists():
            continue
        for f in d.glob("*.desktop"):
            try:
                txt = f.read_text("utf-8", errors="ignore")
                name_line = next((ln[5:].strip() for ln in txt.splitlines() if ln.startswith("Name=")), "")
                if low in (name_line.lower(), f.stem.lower()):
                    if shutil.which("gtk-launch"):
                        return _launch(["gtk-launch", f.stem])
            except Exception:
                continue
    return False


def send_scroll(dx: int, dy: int, x: int | None = None, y: int | None = None) -> bool:
    if x is not None and y is not None:
        if not send_move(x, y):
            return False
    ok = bool(dx or dy)
    if dy != 0:
        btn = "4" if dy > 0 else "5"
        ok = ok and _xdotool("click", "--repeat", str(max(1, min(20, abs(dy) // 20 or 3))), btn)
    if dx != 0:
        btn = "6" if dx < 0 else "7"
        ok = ok and _xdotool("click", "--repeat", str(max(1, min(20, abs(dx) // 20 or 3))), btn)
    return ok


def list_open_apps() -> list[str]:
    """Return running GUI app names (for Private mode picker)."""
    names: set[str] = set()
    if shutil.which("wmctrl"):
        try:
            out = subprocess.check_output(["wmctrl", "-lx"], text=True, stderr=subprocess.DEVNULL, timeout=2)
            for line in out.splitlines():
                parts = line.split()
                if len(parts) >= 3:
                    cls = parts[2].split(".")[-1]
                    if cls and cls not in ("N/A", "freefall_app"):
                        names.add(cls)
        except Exception:
            pass
    if not names:
        names.update(["Firefox", "Chrome", "Terminal", "Files"])
    return sorted(names)
