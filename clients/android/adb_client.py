#!/usr/bin/env python3
"""Freefall Android ADB bridge client (freefall-protocol v1).

Connects an Android device over USB or wireless ADB to a Freefall brain
WebSocket (`ws://127.0.0.1:8765/v1/session`).
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import re
import shlex
import struct
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from typing import Any

from PIL import Image
import websockets

DEFAULT_BRAIN_URL = "ws://127.0.0.1:8765/v1/session"
CLIENT_NAME = "freefall-android/0.2"
MEDIA_SCREEN_FRAME = 1
MAX_WIDTH = 1080
BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
PKG_RE = re.compile(r"^[A-Za-z0-9._]+$")

KEYCODES: dict[str, int] = {
    "escape": 4,      # KEYCODE_BACK
    "back": 4,
    "home": 3,        # KEYCODE_HOME
    "recents": 187,   # KEYCODE_APP_SWITCH
    "return": 66,     # KEYCODE_ENTER
    "enter": 66,
    "backspace": 67,  # KEYCODE_DEL
    "delete": 112,    # KEYCODE_FORWARD_DEL
    "tab": 61,        # KEYCODE_TAB
    "space": 62,      # KEYCODE_SPACE
    "up": 19,
    "down": 20,
    "left": 21,
    "right": 22,
}


class AdbDevice:
    def __init__(self, serial: str | None = None) -> None:
        self.base = ["adb"] + (["-s", serial] if serial else [])

    def run(self, *args: str, timeout: float = 15.0) -> bytes:
        proc = subprocess.run(
            [*self.base, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"adb {' '.join(args)} failed: {err}")
        return proc.stdout

    def screen_size(self) -> tuple[int, int]:
        out = self.run("shell", "wm", "size").decode("utf-8", errors="replace")
        m = re.search(r"(\d+)x(\d+)", out)
        if not m:
            raise RuntimeError(f"could not parse wm size: {out!r}")
        return int(m.group(1)), int(m.group(2))

    def capture_jpeg(self) -> tuple[bytes, int, int, float]:
        png = self.run("exec-out", "screencap", "-p")
        img = Image.open(io.BytesIO(png)).convert("RGB")
        orig_w, orig_h = img.size
        scale = 1.0
        if orig_w > MAX_WIDTH:
            scale = MAX_WIDTH / orig_w
            img = img.resize((MAX_WIDTH, max(1, int(orig_h * scale))), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75)
        return buf.getvalue(), img.width, img.height, scale

    def dump_elements(self, scale: float) -> list[dict[str, Any]]:
        try:
            self.run("shell", "uiautomator", "dump", "/sdcard/freefall_ui.xml", timeout=10.0)
            raw = self.run("exec-out", "cat", "/sdcard/freefall_ui.xml", timeout=5.0)
            root = ET.fromstring(raw.decode("utf-8", errors="replace"))
        except Exception:
            return []
        elements: list[dict[str, Any]] = []
        n = 0
        for node in root.iter("node"):
            is_pw = node.attrib.get("password") == "true"
            clickable = node.attrib.get("clickable") == "true"
            editable = "EditText" in node.attrib.get("class", "")
            text = "" if is_pw else node.attrib.get("text", "").strip()
            desc = "" if is_pw else node.attrib.get("content-desc", "").strip()
            if not (clickable or editable or text or desc):
                continue
            m = BOUNDS_RE.match(node.attrib.get("bounds", ""))
            if not m:
                continue
            x1, y1, x2, y2 = (int(v) for v in m.groups())
            if x2 <= x1 or y2 <= y1:
                continue
            n += 1
            role = "field" if editable else ("button" if clickable else "text")
            el: dict[str, Any] = {
                "n": n,
                "role": role,
                "x": int(x1 * scale),
                "y": int(y1 * scale),
                "w": max(1, int((x2 - x1) * scale)),
                "h": max(1, int((y2 - y1) * scale)),
            }
            if text:
                el["title"] = text[:120]
            if desc:
                el["label"] = desc[:120]
            if node.attrib.get("enabled") == "false":
                el["enabled"] = False
            elements.append(el)
            if n >= 120:
                break
        return elements

    def tap(self, x: int, y: int) -> None:
        self.run("shell", "input", "tap", str(x), str(y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 300) -> None:
        self.run("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms))

    def type_text(self, text: str) -> None:
        escaped = text.replace("\\", "\\\\").replace(" ", "%s")
        self.run("shell", "input", "text", shlex.quote(escaped))

    def keyevent(self, code: int) -> None:
        self.run("shell", "input", "keyevent", str(code))

    def open_package(self, package: str) -> None:
        if not PKG_RE.match(package):
            raise RuntimeError(f"invalid Android package name: {package!r}")
        self.run("shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1")


def encode_media_frame(ts: float, seq: int, jpeg: bytes) -> bytes:
    return struct.pack(">BdI", MEDIA_SCREEN_FRAME, ts, seq) + jpeg


def parse_tokens(line: str) -> list[str]:
    return shlex.split(line)


class AdbFreefallClient:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.adb = AdbDevice(args.serial)
        self.started = time.monotonic()
        self.evt_id = 0
        self.seq = 0
        self.session_id: str | None = None
        self.scale = 1.0
        self.frame_size = [1080, 1920]
        self.elements: list[dict[str, Any]] = []
        self.table_serial = 0

    def now(self) -> float:
        return time.monotonic() - self.started

    def envelope(self, kind: str, data: dict[str, Any]) -> str:
        self.evt_id += 1
        env: dict[str, Any] = {
            "type": kind,
            "id": f"evt_{self.evt_id:016x}",
            "ts": self.now(),
            "data": data,
        }
        if self.session_id:
            env["session"] = self.session_id
        return json.dumps(env)

    def to_device_xy(self, x: float, y: float) -> tuple[int, int]:
        inv = 1.0 / self.scale if self.scale > 0 else 1.0
        return int(round(x * inv)), int(round(y * inv))

    async def send_frame(self, ws: websockets.ClientConnection) -> None:
        captured = self.now()
        jpeg, w, h, scale = await asyncio.to_thread(self.adb.capture_jpeg)
        self.scale = scale
        self.frame_size = [w, h]
        self.seq += 1
        await ws.send(encode_media_frame(self.now(), self.seq, jpeg))
        await ws.send(
            self.envelope(
                "media.frame.meta",
                {
                    "seq": self.seq,
                    "width": w,
                    "height": h,
                    "display": 1,
                    "scale": scale,
                    "captured": captured,
                },
            )
        )
        self.elements = await asyncio.to_thread(self.adb.dump_elements, scale)
        self.table_serial += 1
        await ws.send(
            self.envelope(
                "ax.elements",
                {
                    "table": f"t{self.table_serial}",
                    "frame_seq": self.seq,
                    "frame": self.frame_size,
                    "elements": self.elements,
                },
            )
        )

    async def execute_line(self, line: str) -> tuple[bool, dict[str, Any] | None, str | None]:
        tokens = parse_tokens(line)
        if not tokens:
            return True, {"via": "noop"}, None
        verb = tokens[0].lower()
        if verb in ("say", "done", "note", "task", "inspect"):
            return True, {"via": "noop"}, None
        if verb == "wait" and len(tokens) >= 2:
            await asyncio.sleep(min(int(tokens[1]), 10000) / 1000.0)
            return True, {"via": "wait"}, None
        if self.args.mode != "drive":
            return True, {"via": "dry-run", "planned": [line]}, None

        if verb == "click" and len(tokens) >= 3:
            x, y = self.to_device_xy(float(tokens[1]), float(tokens[2]))
            await asyncio.to_thread(self.adb.tap, x, y)
            return True, {"via": "adb-tap"}, None
        if verb == "double" and len(tokens) >= 3:
            x, y = self.to_device_xy(float(tokens[1]), float(tokens[2]))
            await asyncio.to_thread(self.adb.tap, x, y)
            await asyncio.sleep(0.08)
            await asyncio.to_thread(self.adb.tap, x, y)
            return True, {"via": "adb-double-tap"}, None
        if verb == "drag" and len(tokens) >= 5:
            x1, y1 = self.to_device_xy(float(tokens[1]), float(tokens[2]))
            x2, y2 = self.to_device_xy(float(tokens[3]), float(tokens[4]))
            await asyncio.to_thread(self.adb.swipe, x1, y1, x2, y2, 350)
            return True, {"via": "adb-swipe"}, None
        if verb == "scroll" and len(tokens) >= 5:
            x, y = self.to_device_xy(float(tokens[1]), float(tokens[2]))
            dx, dy = int(float(tokens[3]) / self.scale), int(float(tokens[4]) / self.scale)
            await asyncio.to_thread(self.adb.swipe, x, y, x - dx, y - dy, 250)
            return True, {"via": "adb-scroll"}, None
        if verb == "type" and len(tokens) >= 2:
            if tokens[1].startswith("#") and len(tokens) >= 3:
                el = self._find_el(int(tokens[1][1:]))
                if not el:
                    return False, None, "stale_target"
                x, y = self.to_device_xy(el["x"] + el["w"] / 2, el["y"] + el["h"] / 2)
                await asyncio.to_thread(self.adb.tap, x, y)
                await asyncio.sleep(0.15)
                await asyncio.to_thread(self.adb.type_text, tokens[2])
                return True, {"via": "adb-element-type"}, None
            await asyncio.to_thread(self.adb.type_text, tokens[1])
            return True, {"via": "adb-text"}, None
        if verb == "press" and len(tokens) >= 2:
            if tokens[1].startswith("#"):
                el = self._find_el(int(tokens[1][1:]))
                if not el:
                    return False, None, "stale_target"
                x, y = self.to_device_xy(el["x"] + el["w"] / 2, el["y"] + el["h"] / 2)
                await asyncio.to_thread(self.adb.tap, x, y)
                return True, {"via": "adb-element-press"}, None
            code = KEYCODES.get(tokens[1].lower())
            if code is None:
                return False, None, f"unsupported_key: {tokens[1]}"
            await asyncio.to_thread(self.adb.keyevent, code)
            return True, {"via": "adb-keyevent"}, None
        if verb == "open" and len(tokens) >= 2:
            await asyncio.to_thread(self.adb.open_package, tokens[1])
            return True, {"via": "adb-launch"}, None
        return False, None, f"unsupported_command: {verb}"

    def _find_el(self, n: int) -> dict[str, Any] | None:
        return next((e for e in self.elements if e.get("n") == n), None)

    async def run(self) -> int:
        if self.args.mode == "drive" and not self.args.allow_drive:
            print("error: drive mode controls your Android device; pass --allow-drive", file=sys.stderr)
            return 2
        w, h = self.adb.screen_size()
        modes = ["dry-run"] if self.args.mode == "dry-run" else ["dry-run", self.args.mode]
        create_payload: dict[str, Any] = {
            "client": CLIENT_NAME,
            "platform": "android",
            "displays": [{"id": 1, "width_pt": w, "height_pt": h, "scale": 1.0, "origin": [0.0, 0.0]}],
            "modes": modes,
            "mode": self.args.mode,
            "input_backend": "dry-run" if self.args.mode != "drive" else "adb",
            "capabilities": ["ax.query", "ax.elements"],
        }
        if self.args.mode == "drive":
            create_payload["drive_consent"] = True

        async with websockets.connect(self.args.brain, max_size=16 * 1024 * 1024) as ws:
            await ws.send(self.envelope("session.create", create_payload))
            created = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
            self.session_id = created["data"]["session"]
            print(f"session {self.session_id} connected ({w}x{h}, mode={self.args.mode})")

            await self.send_frame(ws)
            if not self.args.text:
                print("no --text: connection check only")
                return 0
            await ws.send(self.envelope("input.text.append", {"text": self.args.text}))

            deadline = time.monotonic() + self.args.seconds
            last_frame = time.monotonic()
            while time.monotonic() < deadline:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=0.5)
                except asyncio.TimeoutError:
                    if time.monotonic() - last_frame >= 1.2:
                        await self.send_frame(ws)
                        last_frame = time.monotonic()
                    continue
                if isinstance(raw, bytes):
                    continue
                msg = json.loads(raw)
                kind = msg.get("type")
                data = msg.get("data", {})
                if kind == "say":
                    print(f"say: {data.get('text', '')}")
                elif kind == "error":
                    print(f"brain error {data.get('code')}: {data.get('message')}", file=sys.stderr)
                elif kind == "confirm.request":
                    summary = data.get("summary", "")
                    ans = input(f"Confirm action ({summary}) [y/N]: ").strip().lower() == "y" if sys.stdin.isatty() else False
                    await ws.send(self.envelope("confirm.reply", {"confirm_id": data["confirm_id"], "approved": ans}))
                elif kind == "ax.query":
                    await ws.send(
                        self.envelope(
                            "ax.result",
                            {"query_id": data["query_id"], "app": None, "elements": self.elements, "frame": self.frame_size},
                        )
                    )
                elif kind == "computer.commands":
                    results = []
                    for cmd in data.get("cmds", []):
                        ok, obs, err = await self.execute_line(cmd["line"])
                        print(f"{cmd['cmd_id']} ok={ok} {cmd['line']} {err or ''}".strip())
                        res: dict[str, Any] = {"cmd_id": cmd["cmd_id"], "ok": ok, "at": self.now()}
                        if obs is not None:
                            res["observed"] = obs
                        if err is not None:
                            res["error"] = err
                        results.append(res)
                    await ws.send(self.envelope("computer.command.results", {"results": results}))
                    await self.send_frame(ws)
                    last_frame = time.monotonic()
                elif kind == "task.updated":
                    state = data.get("state")
                    if state == "done":
                        return 0
                    if state == "stopped":
                        print("error: task stopped", file=sys.stderr)
                        return 1
            print("error: timed out before task ended", file=sys.stderr)
            return 1


def main() -> int:
    p = argparse.ArgumentParser(description="Freefall Android ADB client")
    p.add_argument("--brain", default=DEFAULT_BRAIN_URL)
    p.add_argument("--serial", default=None, help="ADB device serial (optional)")
    p.add_argument("--mode", choices=["dry-run", "drive", "guide"], default="dry-run")
    p.add_argument("--allow-drive", action="store_true")
    p.add_argument("--text", default=None)
    p.add_argument("--seconds", type=int, default=60)
    return asyncio.run(AdbFreefallClient(p.parse_args()).run())


if __name__ == "__main__":
    raise SystemExit(main())
