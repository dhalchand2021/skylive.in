"""FreeFall's own desktops + their live picture (shown in the window as picture in picture, to watch and to take over).

Desktop 0 is the main one, the one in the window. Every agent gets one of its own, 1 and up (ff_desks.py).

VirtualDesk  starts/stops one desktop (freefall-desktop.service, freefall-desktop@<N>.service) and hands out the env every app and tool must run in.
DeskStream   Mutter RemoteDesktop + ScreenCast on the PRIVATE bus: a PipeWire node for the video and
             Notify* calls for the owner's own mouse/keyboard when the user works inside the picture.
map_point    widget pixel -> desktop pixel (letterboxed picture), None outside the picture.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

UNIT = "freefall-desktop.service"
CURRENT = 0  # the desktop this process works on, see use()
WAKE_POINT = (300, 300)  # never near the top-left: that is the hot corner
BTN = {1: 0x110, 2: 0x112, 3: 0x111}  # GDK button -> evdev left/middle/right


def runtime_dir() -> str:
    run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return re.sub(r"/freefall-desk(-\d+)?$", "", run)


def use(no: int) -> None:
    global CURRENT
    CURRENT = no


def parse_env(text: str) -> dict:
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#"))


def map_point(x: float, y: float, wid: tuple, desk: tuple) -> tuple | None:
    (ww, wh), (dw, dh) = wid, desk
    if min(ww, wh, dw, dh) <= 0:
        return None
    scale = min(ww / dw, wh / dh)
    px, py = (x - (ww - dw * scale) / 2) / scale, (y - (wh - dh * scale) / 2) / scale
    return (px, py) if 0 <= px < dw and 0 <= py < dh else None


class VirtualDesk:
    def __init__(self, runtime: str | None = None, run=subprocess.run, sleep=time.sleep, no: int | None = None):
        self.runtime = runtime or runtime_dir()
        self.no = CURRENT if no is None else no
        self.unit = f"freefall-desktop@{self.no}.service" if self.no else UNIT
        self.env_file = Path(self.runtime) / (f"freefall-desk-{self.no}" if self.no else "freefall-desk") / "env"
        self._run, self._sleep = run, sleep

    def _systemctl(self, *args: str) -> int:
        env = {
            **os.environ,
            "XDG_RUNTIME_DIR": self.runtime,
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.runtime}/bus",
        }
        return self._run(
            ["systemctl", "--user", *args], env=env, capture_output=True, text=True, timeout=30, check=False
        ).returncode

    def running(self) -> bool:
        return self._systemctl("is-active", "--quiet", self.unit) == 0

    def env(self, base: dict | None = None) -> dict | None:
        """Full process env for anything that must live on FreeFall's desktop; None when it is not up."""
        try:
            extra = parse_env(self.env_file.read_text())
        except OSError:
            return None
        if (
            extra.get("FREEFALL_DESK") != "1"
            or not extra.get("DBUS_SESSION_BUS_ADDRESS")
            or not extra.get("WAYLAND_DISPLAY")
        ):
            return None  # half-written: merging it would aim every tool at the owner's real desktop
        env = {
            k: v
            for k, v in (os.environ if base is None else base).items()
            if k not in ("DISPLAY", "XAUTHORITY", "WAYLAND_DISPLAY", "DESKTOP_STARTUP_ID", "XDG_ACTIVATION_TOKEN")
        }
        return {**env, **extra}

    def start(self, ready=None, seconds: float = 20.0) -> dict:
        """Idempotent. ready(env) -> bool proves the shell answers (the extension on the private bus)."""
        if not self.running() and self._systemctl("start", self.unit) != 0:
            raise RuntimeError(f"{self.unit} did not start (journalctl --user -u {self.unit})")
        for i in range(int(seconds / 0.2)):
            if i % 10 == 5 and not self.running():
                raise RuntimeError(f"{self.unit} stopped while starting (journalctl --user -u {self.unit})")
            env = self.env()
            if env and (ready is None or ready(env)):
                return env
            self._sleep(0.2)
        raise RuntimeError("FreeFall's desktop did not come up in time")

    def stop(self) -> None:
        self._systemctl("stop", self.unit)


class DeskStream:
    RD, SC = "org.gnome.Mutter.RemoteDesktop", "org.gnome.Mutter.ScreenCast"

    def __init__(self, env: dict, on_node, connector: str | None = None):
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib

        self.V = GLib.Variant
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        self.bus = Gio.DBusConnection.new_for_address_sync(env["DBUS_SESSION_BUS_ADDRESS"], flags, None, None)
        self.bus.set_exit_on_close(False)
        self._gio = Gio
        self.session = self._call(self.RD, "/org/gnome/Mutter/RemoteDesktop", self.RD, "CreateSession")[0]
        sid = self._call(
            self.RD,
            self.session,
            "org.freedesktop.DBus.Properties",
            "Get",
            self.V("(ss)", (self.RD + ".Session", "SessionId")),
        )[0]
        cast = self._call(
            self.SC,
            "/org/gnome/Mutter/ScreenCast",
            self.SC,
            "CreateSession",
            self.V("(a{sv})", ({"remote-desktop-session-id": self.V("s", sid)},)),
        )[0]
        if connector is None:
            state = self._call(
                "org.gnome.Mutter.DisplayConfig",
                "/org/gnome/Mutter/DisplayConfig",
                "org.gnome.Mutter.DisplayConfig",
                "GetCurrentState",
            )
            connector = state[1][0][0][0]
        self.stream = self._call(
            self.SC,
            cast,
            self.SC + ".Session",
            "RecordMonitor",
            self.V("(sa{sv})", (connector, {"cursor-mode": self.V("u", 1)})),
        )[0]
        self.bus.signal_subscribe(
            None,
            self.SC + ".Stream",
            "PipeWireStreamAdded",
            self.stream,
            None,
            Gio.DBusSignalFlags.NONE,
            lambda *a: on_node(a[5].unpack()[0]),
        )
        self._call(self.RD, self.session, self.RD + ".Session", "Start")
        # a new device loses part of its first event: spend it here, not on the owner's first click or letter
        for _ in range(2):
            self.motion(*WAKE_POINT)
        for down in (True, False):
            self.key(50, down)  # left shift
            self._notify("NotifyPointerButton", "(ib)", 0x113, down)  # side button: does nothing anywhere

    def _call(self, dest, path, iface, method, params=None):
        res = self.bus.call_sync(dest, path, iface, method, params, None, self._gio.DBusCallFlags.NONE, 5000, None)
        return res.unpack() if res is not None else ()

    def _notify(self, method: str, sig: str, *args) -> None:
        # fire and forget: pointer motion must never block the UI thread
        self.bus.call(
            self.RD,
            self.session,
            self.RD + ".Session",
            method,
            self.V(sig, args),
            None,
            self._gio.DBusCallFlags.NO_AUTO_START,
            2000,
            None,
            None,
        )

    def motion(self, x: float, y: float) -> None:
        self._notify("NotifyPointerMotionAbsolute", "(sdd)", self.stream, float(x), float(y))

    def button(self, gdk_button: int, pressed: bool) -> None:
        if gdk_button in BTN:
            self._notify("NotifyPointerButton", "(ib)", BTN[gdk_button], bool(pressed))

    def scroll(self, dy: float) -> None:
        self._notify("NotifyPointerAxisDiscrete", "(ui)", 0, 1 if dy > 0 else -1)

    def key(self, hw_keycode: int, pressed: bool) -> None:
        self._notify("NotifyKeyboardKeycode", "(ub)", hw_keycode - 8, bool(pressed))  # X keycode -> evdev

    def close(self) -> None:
        try:
            self._call(self.RD, self.session, self.RD + ".Session", "Stop")
        except Exception:  # noqa: BLE001 - desktop already gone
            pass
