"""Opt-in live input backend powered by a local `cua-driver` process.

Routes Freefall's planned `OSEvent` stream into `cua-driver` MCP tools (`click`,
`drag`, `scroll`, `move_cursor`, `type_text`, `press_key`, `hotkey`) so actions
can execute in background windows without moving the user's cursor or stealing
focus, while staying 100% behind Freefall's `Executor`, `SafetyGate`, dry-run
default, and `KillSwitch`.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .cua_driver_client import CuaDriverClient, CuaDriverError
from .cua_driver_install import resolve_binary
from .events import OSEvent
from .keys import MODIFIER_FLAGS, MODIFIERS

DeliveryMode = Literal["background", "foreground"]

# Map Freefall canonical key names (`act/keys.py`) to `cua-driver` key names.
_KEY_MAP: dict[str, str] = {
    "cmd": "cmd",
    "rightcmd": "cmd",
    "shift": "shift",
    "rightshift": "shift",
    "option": "option",
    "rightoption": "option",
    "control": "ctrl",
    "rightcontrol": "ctrl",
    "fn": "fn",
    "return": "return",
    "tab": "tab",
    "space": "space",
    "delete": "delete",
    "forwarddelete": "forwarddelete",
    "escape": "escape",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pagedown": "pagedown",
    "left": "left",
    "right": "right",
    "up": "up",
    "down": "down",
}

_MODIFIER_ORDER = ("cmd", "ctrl", "option", "shift", "fn")
_FLAG_MODIFIERS: tuple[tuple[int, str], ...] = (
    (MODIFIER_FLAGS["cmd"], "cmd"),
    (MODIFIER_FLAGS["control"], "ctrl"),
    (MODIFIER_FLAGS["option"], "option"),
    (MODIFIER_FLAGS["shift"], "shift"),
    (MODIFIER_FLAGS["fn"], "fn"),
)


@dataclass(frozen=True)
class CuaDriverTarget:
    """Where `cua-driver` actions and captures go: one background window or the desktop."""

    kind: Literal["desktop", "window"] = "desktop"
    pid: int | None = None
    window_id: int | None = None
    display_id: str = "primary"
    origin_x: float = 0.0
    origin_y: float = 0.0
    scale: float = 1.0
    app_name: str = ""

    def __post_init__(self) -> None:
        if self.kind == "window" and (self.pid is None or self.window_id is None):
            raise ValueError("window target requires both pid and window_id")
        if self.scale <= 0:
            raise ValueError(f"target scale must be positive, got {self.scale}")

    def scope_args(self) -> dict[str, Any]:
        """Per-call targeting parameters accepted by `cua-driver` action tools.

        `cua-driver` rejects mixing the structured `target` object with the
        legacy top-level `scope`, `pid`, or `window_id` keys, so emit `target`
        alone.
        """
        if self.kind == "window":
            return {"target": {"kind": "window", "pid": self.pid, "window_id": self.window_id}}
        return {"target": {"kind": "desktop", "display_id": self.display_id}}

    def map_point(self, x: float, y: float) -> tuple[float, float]:
        """Convert Freefall global point coordinates into `cua-driver` pixel coordinates."""
        return round((x - self.origin_x) * self.scale, 1), round((y - self.origin_y) * self.scale, 1)


def _extract_json_payload(result: dict[str, Any]) -> Any:
    structured = result.get("structuredContent")
    if structured is not None:
        return structured
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                try:
                    return json.loads(str(item["text"]))
                except json.JSONDecodeError:
                    continue
    return None


def parse_window_spec(spec: str) -> tuple[int, int] | None:
    """Parse `'PID:WINDOW_ID'` into `(pid, window_id)`, or None for an app-name spec."""
    text = spec.strip()
    if ":" not in text:
        return None
    left, sep, right = text.partition(":")
    if sep and left.isdigit() and right.isdigit():
        return int(left), int(right)
    return None


def resolve_window_target(
    client: CuaDriverClient,
    spec: str,
    *,
    scale: float = 1.0,
) -> CuaDriverTarget:
    """Resolve `--cua-window` (`PID:WINDOW_ID` or app name/bundle id) via `list_windows`."""
    cleaned = spec.strip()
    if not cleaned:
        raise CuaDriverError("cua-driver window target cannot be empty")
    parsed = parse_window_spec(cleaned)
    if parsed is not None:
        pid, window_id = parsed
        return CuaDriverTarget(kind="window", pid=pid, window_id=window_id, scale=scale)

    result = client.call_tool("list_windows", {"app": cleaned, "on_screen_only": False})
    payload = _extract_json_payload(result)
    windows: list[dict[str, Any]] = []
    if isinstance(payload, dict) and isinstance(payload.get("windows"), list):
        windows = [w for w in payload["windows"] if isinstance(w, dict)]
    elif isinstance(payload, list):
        windows = [w for w in payload if isinstance(w, dict)]

    if not windows:
        raise CuaDriverError(f"no window matched {cleaned!r}")
    chosen = windows[0]
    pid_raw = chosen.get("pid")
    wid_raw = chosen.get("window_id", chosen.get("id"))
    if not isinstance(pid_raw, int) or not isinstance(wid_raw, int):
        raise CuaDriverError(f"list_windows entry for {cleaned!r} is missing pid/window_id")
    raw_bounds = chosen.get("bounds")
    bounds = raw_bounds if isinstance(raw_bounds, dict) else {}
    raw_x = bounds.get("x", 0.0)
    raw_y = bounds.get("y", 0.0)
    origin_x = float(raw_x) if isinstance(raw_x, (int, float)) else 0.0
    origin_y = float(raw_y) if isinstance(raw_y, (int, float)) else 0.0
    app_name = str(chosen.get("app") or chosen.get("owner_name") or cleaned)
    return CuaDriverTarget(
        kind="window",
        pid=pid_raw,
        window_id=wid_raw,
        origin_x=origin_x,
        origin_y=origin_y,
        scale=scale,
        app_name=app_name,
    )


def _cua_key(key: str | None) -> str:
    if not key:
        raise ValueError("missing key name")
    low = key.strip().lower()
    if low in _KEY_MAP:
        return _KEY_MAP[low]
    return low


def _modifiers_from_flags(flags: int) -> list[str]:
    mods = [name for mask, name in _FLAG_MODIFIERS if flags & mask]
    return [m for m in _MODIFIER_ORDER if m in mods]


@dataclass
class _PendingPress:
    x: float
    y: float
    button: str
    click_state: int
    flags: int
    dragged: bool = False
    last_x: float = 0.0
    last_y: float = 0.0


@dataclass
class _PendingClick:
    x: float
    y: float
    button: str
    count: int
    flags: int


class CuaDriverBackend:
    """Opt-in Freefall live input backend speaking MCP stdio to `cua-driver`."""

    name = "cua-driver"

    def __init__(
        self,
        *,
        client: CuaDriverClient | None = None,
        binary_path: str | Path | None = None,
        data_dir: str | Path | None = None,
        auto_install: bool = False,
        target: CuaDriverTarget | None = None,
        delivery_mode: DeliveryMode = "background",
        scale: float = 1.0,
        origin: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        if delivery_mode not in ("background", "foreground"):
            raise ValueError(f"cua-driver delivery_mode must be background or foreground, got {delivery_mode!r}")
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            exe = resolve_binary(
                explicit_path=binary_path,
                data_dir=data_dir,
                auto_install=auto_install,
            )
            self._client = CuaDriverClient(binary_path=exe)
            self._owns_client = True

        self.target = target or CuaDriverTarget(
            kind="desktop",
            origin_x=origin[0],
            origin_y=origin[1],
            scale=scale,
        )
        self.delivery_mode: DeliveryMode = delivery_mode
        self._last_point: tuple[float, float] | None = None
        self._pending_move: tuple[float, float] | None = None
        self._pending_press: _PendingPress | None = None
        self._pending_click: _PendingClick | None = None
        # Modifier keys currently held down across events (`key -> used_in_combo`).
        self._held_modifiers: dict[str, bool] = {}

    @property
    def client(self) -> CuaDriverClient:
        return self._client

    def _base_args(self, *, include_delivery: bool = True) -> dict[str, Any]:
        args = self.target.scope_args()
        if include_delivery:
            args["delivery_mode"] = self.delivery_mode
        return args

    def _active_modifiers(self, flags: int) -> list[str]:
        combined = set(_modifiers_from_flags(flags))
        for raw in self._held_modifiers:
            combined.add(_cua_key(raw))
        return [m for m in _MODIFIER_ORDER if m in combined]

    def _mark_held_modifiers_used(self) -> None:
        for key in list(self._held_modifiers):
            self._held_modifiers[key] = True

    def _flush_pending_click(self) -> None:
        click = self._pending_click
        if click is None:
            return
        self._pending_click = None
        mx, my = self.target.map_point(click.x, click.y)
        args = self._base_args()
        args.update({"x": mx, "y": my, "button": click.button, "count": click.count})
        mods = self._active_modifiers(click.flags)
        if mods:
            args["modifier"] = mods
            self._mark_held_modifiers_used()
        self._client.call_tool("click", args)

    def _flush_pending_move(self) -> None:
        move = self._pending_move
        if move is None:
            return
        self._pending_move = None
        mx, my = self.target.map_point(move[0], move[1])
        args = self._base_args(include_delivery=self.target.kind == "desktop")
        args.update({"x": mx, "y": my})
        self._client.call_tool("move_cursor", args)

    def post(self, e: OSEvent) -> None:
        if e.kind == "sleep":
            time.sleep(e.ms / 1000.0)
            return

        if e.kind == "mouse_move":
            self._flush_pending_click()
            if e.x is not None and e.y is not None:
                self._last_point = (e.x, e.y)
                self._pending_move = (e.x, e.y)
            return

        if e.kind == "mouse_down":
            self._pending_move = None
            point = (e.x, e.y) if e.x is not None and e.y is not None else self._last_point
            if point is None:
                raise CuaDriverError("mouse_down without coordinates or prior pointer position")
            self._last_point = point
            # If a previous click is queued and this is NOT the next click of a
            # multi-click sequence at the same spot, flush the prior click first.
            if self._pending_click is not None and not (
                e.click_state > self._pending_click.count
                and e.button == self._pending_click.button
                and (self._pending_click.x, self._pending_click.y) == point
            ):
                self._flush_pending_click()
            self._pending_press = _PendingPress(
                x=point[0],
                y=point[1],
                button=e.button,
                click_state=e.click_state,
                flags=e.flags,
                last_x=point[0],
                last_y=point[1],
            )
            return

        if e.kind == "mouse_drag":
            if e.x is not None and e.y is not None:
                self._last_point = (e.x, e.y)
                if self._pending_press is not None:
                    self._pending_press.dragged = True
                    self._pending_press.last_x = e.x
                    self._pending_press.last_y = e.y
            return

        if e.kind == "mouse_up":
            press = self._pending_press
            self._pending_press = None
            if press is None:
                return
            end_x = e.x if e.x is not None else press.last_x
            end_y = e.y if e.y is not None else press.last_y
            self._last_point = (end_x, end_y)
            if press.dragged or (end_x, end_y) != (press.x, press.y):
                self._pending_click = None
                fx, fy = self.target.map_point(press.x, press.y)
                tx, ty = self.target.map_point(end_x, end_y)
                args = self._base_args()
                args.update(
                    {
                        "from_x": fx,
                        "from_y": fy,
                        "to_x": tx,
                        "to_y": ty,
                        "button": press.button,
                    }
                )
                mods = self._active_modifiers(press.flags | e.flags)
                if mods:
                    args["modifier"] = mods
                    self._mark_held_modifiers_used()
                self._client.call_tool("drag", args)
            else:
                self._pending_click = _PendingClick(
                    x=press.x,
                    y=press.y,
                    button=press.button,
                    count=max(press.click_state, 1),
                    flags=press.flags | e.flags,
                )
            return

        if e.kind == "scroll":
            self._flush_pending_click()
            self._pending_move = None
            point = (e.x, e.y) if e.x is not None and e.y is not None else self._last_point
            if point is not None:
                self._last_point = point
            # OSEvent uses CGEvent line sign convention: dy < 0 = down, dy > 0 = up,
            # dx < 0 = right, dx > 0 = left.
            steps: list[tuple[str, int]] = []
            if e.dy:
                steps.append(("down" if e.dy < 0 else "up", min(50, max(1, abs(e.dy)))))
            if e.dx:
                steps.append(("right" if e.dx < 0 else "left", min(50, max(1, abs(e.dx)))))
            for direction, amount in steps:
                args = self._base_args()
                args.update({"direction": direction, "amount": amount})
                if point is not None:
                    mx, my = self.target.map_point(point[0], point[1])
                    args["x"] = mx
                    args["y"] = my
                self._client.call_tool("scroll", args)
            return

        if e.kind == "unicode":
            self._flush_pending_click()
            self._flush_pending_move()
            text = e.text or ""
            if not text:
                return
            args = self._base_args()
            args["text"] = text
            self._client.call_tool("type_text", args)
            return

        if e.kind == "key_down":
            self._flush_pending_click()
            self._flush_pending_move()
            raw = (e.key or "").strip().lower()
            if raw in MODIFIERS:
                self._held_modifiers.setdefault(raw, False)
                return
            key_name = _cua_key(raw)
            mods = self._active_modifiers(e.flags)
            args = self._base_args()
            if mods:
                self._mark_held_modifiers_used()
                args["keys"] = [*mods, key_name]
                self._client.call_tool("hotkey", args)
            else:
                args["key"] = key_name
                self._client.call_tool("press_key", args)
            return

        if e.kind == "key_up":
            raw = (e.key or "").strip().lower()
            if raw in MODIFIERS:
                used = self._held_modifiers.pop(raw, True)
                if not used:
                    args = self._base_args()
                    args["key"] = _cua_key(raw)
                    self._client.call_tool("press_key", args)
            return

        raise ValueError(f"unknown event kind {e.kind}")

    def end_command(self) -> None:
        """Flush a buffered click or standalone move at the end of a command."""
        self._flush_pending_click()
        self._flush_pending_move()

    def abort_command(self) -> None:
        """Drop any uncommitted partial gesture on kill switch or command error."""
        self._pending_move = None
        self._pending_press = None
        self._pending_click = None
        self._held_modifiers.clear()

    def close(self) -> None:
        self.abort_command()
        if self._owns_client:
            self._client.close()
