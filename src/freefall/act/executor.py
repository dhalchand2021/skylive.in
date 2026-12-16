"""Executor: runs validated commands as OS input (live) or prints them (dry-run)."""
from __future__ import annotations

import asyncio
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from ..clock import SessionClock
from ..commands import ELEMENT_VERBS, Command
from ..safety.killswitch import KillSwitch
from ..types import Frame
from . import open_win
from .events import HeldState, OSEvent, plan_events, release_all
from .mapping import Mapping

INPUT_VERBS = {"move", "click", "double", "drag", "scroll", "type", "press", "hold", "release", "wait"}


@dataclass
class ExecResult:
    command: Command
    events: list[OSEvent] = field(default_factory=list)
    posted_t: float | None = None  # session time the last OS event was posted
    injected: bool = False
    error: str | None = None
    planned: dict[str, Any] | None = None  # dry-run target for an `open` command


class Executor:
    def __init__(self, backend, clock: SessionClock, killswitch: KillSwitch | None = None, live: bool = False):
        self.backend = backend
        self.clock = clock
        self.killswitch = killswitch or KillSwitch()
        self.live = live
        self.held = HeldState()

    async def execute(self, cmd: Command, frame: Frame | None) -> ExecResult:
        res = ExecResult(cmd)
        if cmd.verb in ELEMENT_VERBS:
            # Only a client that sent the element table can act on its ids.
            res.error = "element commands need a client with an element table"
            return res
        if cmd.verb == "open":
            return await self._execute_open(cmd, res)
        if cmd.verb not in INPUT_VERBS:
            res.posted_t = self.clock.now()
            return res
        try:
            mapping = Mapping.for_frame(frame) if frame is not None else None
            res.events = plan_events(cmd, mapping, deepcopy(self.held))
        except Exception as exc:
            res.error = str(exc)
            return res
        try:
            await self._post_events(res)
        except BaseException:
            self.release_all()
            raise
        if res.error:
            self.release_all()
        res.posted_t = self.clock.now()
        res.injected = self.live and res.error is None
        return res

    async def _execute_open(self, cmd: Command, res: ExecResult) -> ExecResult:
        windows = sys.platform == "win32"
        # Stop must win before resolution or any launcher call. Non-Windows
        # dry-run keeps its original no-op behavior below.
        if (self.live or windows) and self.killswitch.stopped:
            res.error = "stopped by kill switch"
            if not self.live:
                res.posted_t = self.clock.now()
            return res
        if self.live:
            if not windows:
                # Opening apps and folders on other platforms is done by the
                # Freefall app client.
                res.error = "open needs the Freefall app client"
                return res
            try:
                target = open_win.resolve_open_target(cmd.args.get("text", ""))
                open_win.launch_open_target(target)
            except Exception as exc:
                res.error = str(exc) or type(exc).__name__
                return res
            res.posted_t = self.clock.now()
            res.injected = True
            return res
        if windows:
            try:
                target = open_win.resolve_open_target(cmd.args.get("text", ""))
            except Exception as exc:
                res.error = str(exc) or type(exc).__name__
            else:
                res.planned = target.as_dict()
            res.posted_t = self.clock.now()
            return res
        res.posted_t = self.clock.now()
        return res

    async def _post_events(self, res: ExecResult) -> None:
        prev: OSEvent | None = None
        for ev in res.events:
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            if ev.kind == "sleep":
                await asyncio.sleep(ev.ms / 1000.0)
                continue
            if self.live and prev is not None and prev.kind == "mouse_move" and ev.kind == "mouse_down":
                await asyncio.sleep(0.015)  # let the target see hover before the press
            if self.killswitch.stopped:
                res.error = "stopped by kill switch"
                break
            self.backend.post(ev)
            if ev.kind == "key_down" and ev.key not in self.held.keys:
                self.held.keys.append(ev.key)
            elif ev.kind == "key_up" and ev.key in self.held.keys:
                self.held.keys.remove(ev.key)
            elif ev.kind == "mouse_down":
                self.held.button = ev.button
            elif ev.kind == "mouse_up":
                self.held.button = None
            prev = ev

    def release_all(self) -> list[OSEvent]:
        evs = release_all(self.held)
        for ev in evs:
            try:
                self.backend.post(ev)
            except Exception:
                pass
        return evs
