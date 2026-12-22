"""Persistent Windows client of the shared brain, protocol and MCP session.

The UI owns consent and presentation. This module owns capture, frame-bound
UIA, input interruption and audio. Bounded daemon lanes keep hung native calls
away from Tk and permit shutdown without waiting for an unresponsive target.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict, deque
from concurrent.futures import Future
from functools import partial
import json
import math
import os
from pathlib import Path
import queue
import threading
import time

from .act.backend import make_input_backend
from .act.executor import Executor
from .act.interrupt import UserInputMonitor
from .act.mapping import Mapping
from .commands import Command, ELEMENT_REF_VERBS, ELEMENT_VERBS, GUIDE_VERBS, MUTATING, parse_line
from .elements import parse_table
from .safety.killswitch import KillSwitch
from .server import Hub, _start_windows_control, socket_path
from .server.session import HEADER, MODES, Session
from .tasks import TaskStore
from .types import DisplayGeometry, Frame


class NativeLane:
    """Serial native thread; cancelling a waiter cancels queued work too."""

    def __init__(self, name):
        self.jobs = queue.Queue(maxsize=8)
        self.closed = False
        self._state_lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, name=name, daemon=True)
        self.thread.start()

    def _run(self):
        while (item := self.jobs.get()) is not None:
            future, callback = item
            if future.set_running_or_notify_cancel():
                try:
                    result = callback()
                except BaseException as exc:
                    future.set_exception(exc)
                else:
                    future.set_result(result)

    async def call(self, callback, *args, timeout=10.0, **kwargs):
        future = Future()
        with self._state_lock:
            if self.closed:
                raise RuntimeError("native session is closed")
            try:
                self.jobs.put_nowait((future, partial(callback, *args, **kwargs)))
            except queue.Full as exc:
                raise RuntimeError("native backend is busy") from exc
        async with asyncio.timeout(timeout):
            return await asyncio.wrap_future(future)

    def close(self, cleanup=None):
        with self._state_lock:
            if self.closed:
                return
            self.closed = True
            while True:
                try:
                    item = self.jobs.get_nowait()
                    if item is not None:
                        item[0].cancel()
                except queue.Empty:
                    break
            # Submissions share _state_lock, so no job can land behind this
            # sentinel after close has drained the queue.
            self.jobs.put_nowait(None)
        if cleanup is not None:
            # A native callback may be blocked in a synchronous Win32 call.
            # Teardown must not sit behind that callback in the same queue.
            def run_cleanup():
                try:
                    cleanup()
                except BaseException:
                    pass

            threading.Thread(target=run_cleanup, name=f"{self.thread.name}-cleanup", daemon=True).start()


class ActionGate:
    """Linearize native side effects with Stop and session shutdown."""

    def __init__(self):
        self.lock = threading.RLock()
        self.epoch = 0
        self.closed = False

    def invalidate(self):
        # If an OS/UIA side effect is already inside perform(), wait for that
        # operation to finish before Stop returns. Later side effects see the
        # new epoch and are rejected, even when their native read is still in
        # progress on a lane thread.
        with self.lock:
            self.epoch += 1

    def perform(self, epoch, callback):
        with self.lock:
            if self.closed or epoch != self.epoch:
                return False, None
            return True, callback()

    def close(self):
        with self.lock:
            self.closed = True
            self.epoch += 1


def _commands_with_frame_seq(event):
    """Apply the protocol batch frame fallback to each command item."""
    data = event.get("data", {})
    batch_seq = data.get("frame_seq")
    result = []
    for original in data.get("cmds", []):
        if not isinstance(original, dict):
            continue
        item = dict(original)
        if "frame_seq" not in item and "seq" not in item and type(batch_seq) is int:
            item["frame_seq"] = batch_seq
        result.append(item)
    return result


class DesktopBrainSession(Session):
    """Apply native lifecycle checks to every entry, including MCP calls."""

    def __init__(self, owner, cfg):
        super().__init__(cfg, owner)
        # This in-process session belongs to the Windows desktop app. The
        # upstream Session also uses `owner` for its authenticated app role.
        self.desktop = owner
        self.owner = True

    def validate_mode(self, mode):
        super().validate_mode(mode)
        if mode == "drive" and (
            not self.desktop._hooks_healthy()
        ):
            raise ValueError("Mouse and keyboard monitoring is unavailable")
        if mode == "background" and self.desktop.target is None:
            raise ValueError("Choose a target application for Background mode")

    async def start(self, *args, **kwargs):
        self.idle()
        self.desktop.rearm()
        result = await super().start(*args, **kwargs)
        self.desktop.changed.set()
        return result

    async def call(self, op, **args):
        if op == "act":
            self.idle()
            self.desktop.rearm()
        result = await super().call(op, **args)
        if op == "set_mode":
            self.desktop.events.emit("mode", mode=self.mode)
        return result

    async def live_start(self, provider=None):
        self.desktop.rearm()
        return await super().live_start(provider)

    async def stop(self, notify=True):
        self.desktop.invalidate_input("Stopped")
        await super().stop(notify)
        await self.desktop.cancel_actions()


class WindowsSession:
    """Native protocol transport. Factories allow controlled backend tests."""

    def __init__(self, cfg, events, *, capture_factory=None, accessibility=None,
                 targets=None, display_picker=None, backend_factory=make_input_backend,
                 monitor_factory=UserInputMonitor, audio_factory=None):
        if targets is None:
            from . import windows_accessibility as targets
        if capture_factory is None:
            from .windows_capture import CaptureSession
            capture_factory = CaptureSession
        if display_picker is None:
            from .capture.displays import pick_display
            display_picker = pick_display
        self.cfg, self.events = cfg, events
        self.capture_factory = capture_factory
        self.ax = accessibility if accessibility is not None else targets.Accessibility()
        self.targets, self.display_picker = targets, display_picker
        self.backend_factory, self.monitor_factory = backend_factory, monitor_factory
        self.audio_factory = audio_factory
        self.capture_lane = NativeLane("freefall-windows-capture")
        self.ax_lane = NativeLane("freefall-windows-uia")
        self.target = self.capture = self.audio = self.monitor = self.executor = None
        self.control = self.capture_task = None
        self.capture_refresh_tasks = set()
        self.dispatch_task = self.action_task = None
        self.hooks_available = False
        self.killswitch = KillSwitch()
        self.action_gate = ActionGate()
        self.epoch = 0
        self.frames = OrderedDict()
        self.tables = OrderedDict()
        self.outbound = asyncio.Queue(maxsize=64)
        self.changed = asyncio.Event()
        self.session = DesktopBrainSession(self, cfg)
        self.hub = Hub(cfg)
        self.closed = False
        self.speech = True
        self.speech_voice = "system"
        self.tts_voice = ""
        self.speech_rate = 0.5
        self.pointer_tolerance = "standard"
        self._pointer_moves = deque()
        self._pointer_lock = threading.Lock()
        self.capture_error = None
        self._last_frame_event = self._last_state = None
        self._pointer = {"x": 0.0, "y": 0.0}
        self.loop = None

    def _hooks_healthy(self) -> bool:
        """Return whether the listen-only input monitor can guard Drive.

        ``UserInputMonitor`` records installation failures in ``error``.  A
        hook thread can also exit after startup, though, and that path does
        not necessarily have a Win32 error to report.  Treat an exited
        monitor thread as unavailable so ``stop``/``rearm`` cannot silently
        restore Drive without the user-input safety guard.
        """
        monitor = self.monitor
        if not self.hooks_available or monitor is None or monitor.error:
            return False
        thread = getattr(monitor, "_thread", None)
        if thread is not None and not thread.is_alive():
            return False
        return True

    async def open(self, options, *, control=True):
        """Open the native session and unwind every partial startup failure."""
        try:
            return await self._open(options, control=control)
        except BaseException:
            await self._rollback_open()
            raise

    async def _open(self, options, *, control=True):
        self.loop = asyncio.get_running_loop()
        self.speech, self.speech_voice = options.get("speech", True), options.get("speech_voice", "system")
        self.tts_voice = options.get("tts_voice", "")
        self.speech_rate = float(options.get("speech_rate", 0.5))
        self.pointer_tolerance = options.get("pointer_tolerance", "standard")
        self.session.confirmations = options.get("confirmations") is not False
        mode = options.get("mode", "drive" if options.get("live") else "dry-run")
        if mode not in MODES:
            raise ValueError("Unknown input mode")
        if options.get("target") not in (None, ""):
            self.target = await self.ax_lane.call(self.targets.resolve_target, options["target"])
        if options.get("capture", "screen") == "app" and self.target is None:
            raise ValueError("Choose a target application for Private capture")
        display = await self.capture_lane.call(self.display_picker, options.get("display", 1))
        self.capture = self.capture_factory(
            target=self.target, private=options.get("capture", "screen") == "app",
            display_index=display.display_id, max_edge=self.cfg.max_edge,
            jpeg_quality=self.cfg.jpeg_quality, exclude_apps=self.cfg.exclude_bundle_ids)
        await self.capture_lane.call(self.capture.start)
        monitor = self.monitor_factory(self.killswitch, on_user_input=self._physical_input,
            on_mouse_move=self._pointer_move,
            on_kill=lambda: self._schedule_interrupt("escape"))
        # Keep the object reachable before start(): a hook installation error
        # still needs stop() during the startup rollback.
        self.monitor = monitor
        started_monitor = monitor.start()
        if started_monitor is not None:
            self.monitor = started_monitor
        self.hooks_available = not self.monitor.error
        if self.monitor.error:
            self.events.log(self.monitor.error)
        modes = ["dry-run", "guide"] + (["background"] if self.target is not None else [])
        if self._hooks_healthy():
            modes.append("drive")
        capabilities = ["ax.query", "live", "voice.out"]
        if self.target is not None:
            capabilities.append("ax.elements")
        await self.session.create(dict(
            client="Freefall Windows/0.2", mode=mode, modes=modes, input_backend="Win32/UIA",
            drive_consent=options.get("drive_consent") is True,
            confirmations=options.get("confirmations") is not False,
            target_app=self.target.name if self.target is not None else None,
            capture=options.get("capture", "screen"), capabilities=capabilities,
            displays=[dict(id=display.display_id, width_pt=display.width_pt,
                height_pt=display.height_pt, origin=[display.x, display.y], scale=1)]))
        self.session.tasks.close()
        self.session.tasks = TaskStore(Path(self.cfg.data_dir) / "tasks.sqlite", session=self.session.id)
        for task in self.session.tasks.list():
            if task.status == "active":
                self.session.stopped.add(task.id)
                self.session.tasks.done(task.id)
        self.dispatch_task = asyncio.create_task(self._dispatch())
        await self.capture_once()
        if not self.frames or self.capture_error:
            raise RuntimeError(self.capture_error or "No usable screen frame; wake the display or restore the target window")
        self.capture_task = asyncio.create_task(self._capture_loop())
        self.hub.sessions.add(self.session)
        if control:
            path = socket_path(int(os.getenv("FREEFALL_PORT", "8765")))
            if path.is_file():
                from .mcp import Bridge
                existing = await Bridge._open_windows(path)
                if existing is not None:
                    existing[1].close()
                    raise RuntimeError("Another Freefall session is connected; close it before opening this desktop")
            self.control = await _start_windows_control(self.hub, path)
        await self.session.publish_tasks()
        self.events.emit("ready", session=self.session.id,
            control=str(self.control.path) if self.control else "", modes=modes)
        return self

    async def _rollback_open(self):
        """Release resources acquired before session.create or capture validation."""
        if (self.closed and self.capture is None and self.monitor is None and self.control is None
                and not self.capture_refresh_tasks):
            self.capture_lane.close()
            self.ax_lane.close()
            return
        self.closed = True
        self.action_gate.close()
        self.hub.sessions.discard(self.session)
        if self.control is not None:
            control, self.control = self.control, None
            try:
                await control.__aexit__(None, None, None)
            except BaseException:
                pass
        jobs = [task for task in (
            self.capture_task, *self.capture_refresh_tasks, self.dispatch_task, self.action_task
        ) if task is not None]
        for task in jobs:
            task.cancel()
        if jobs:
            try:
                await asyncio.gather(*jobs, return_exceptions=True)
            except BaseException:
                pass
        self.capture_refresh_tasks.clear()
        try:
            await self.session.close()
        except BaseException:
            pass
        if self.monitor is not None:
            monitor = self.monitor
            try:
                monitor.stop()
            except BaseException:
                pass
        if self.audio is not None:
            audio = self.audio
            try:
                await audio.stop_input()
            except BaseException:
                pass
            finally:
                try:
                    audio.close()
                except BaseException:
                    pass
        capture = self.capture
        if capture is not None:
            self.capture_lane.close(capture.close)
        else:
            self.capture_lane.close()
        self.ax_lane.close()

    def _schedule_interrupt(self, scope):
        loop = self.loop
        if loop is None or self.closed:
            return

        async def trigger():
            if self.closed:
                return
            try:
                await self.interrupt(scope)
            except Exception as exc:
                self.events.log(f"Input interruption failed: {exc}")

        def schedule():
            if not self.closed:
                asyncio.create_task(trigger())

        try:
            loop.call_soon_threadsafe(schedule)
        except RuntimeError:
            pass

    def _physical_input(self, kind, keycode=None, at=None):
        if self.session.mode not in {"drive", "dry-run"} or self.closed:
            return
        if (self.session.job is not None and not self.session.job.done()) or self.session.live is not None:
            self.killswitch.trigger("User input")
            self._schedule_interrupt(kind)

    def _pointer_move(self, x, y):
        if self.session.mode not in {"drive", "dry-run"} or self.closed:
            return
        if not ((self.session.job is not None and not self.session.job.done()) or self.session.live is not None):
            with self._pointer_lock:
                self._pointer_moves.clear()
            return
        threshold, window, distance = {
            "sensitive": (2, 0.25, 0),
            "standard": (3, 0.25, 0),
            "assistive": (3, 0.5, 48),
        }.get(self.pointer_tolerance, (3, 0.25, 0))
        now = time.monotonic()
        with self._pointer_lock:
            while self._pointer_moves and now - self._pointer_moves[0][0] > window:
                self._pointer_moves.popleft()
            self._pointer_moves.append((now, float(x), float(y)))
            if len(self._pointer_moves) < threshold:
                return
            first = self._pointer_moves[0]
            if distance and math.hypot(float(x) - first[1], float(y) - first[2]) < distance:
                return
            self._pointer_moves.clear()
        self._physical_input("mouse_move")

    def invalidate_input(self, reason):
        self.epoch += 1
        self.action_gate.invalidate()
        self.killswitch.trigger(reason)
        released = []
        if self.executor is not None:
            released = [event.describe() for event in self.executor.release_all()]
        if self.audio is not None:
            self.audio.interrupt()
        return released

    async def cancel_actions(self):
        task = self.action_task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    def rearm(self):
        if self.capture_error:
            raise ValueError(self.capture_error)
        if self.session.mode == "drive" and not self._hooks_healthy():
            raise ValueError("Mouse and keyboard monitoring is unavailable")
        newest = self.session.ring.newest()
        if newest is None or self.session.clock.now() - newest.t > 5:
            raise ValueError("Waiting for a fresh screen frame")
        if self.executor is not None:
            self.executor.release_all()
        with self._pointer_lock:
            self._pointer_moves.clear()
        self.killswitch = KillSwitch()
        if self.monitor is not None:
            self.monitor.killswitch = self.killswitch
        if self.executor is not None:
            self.executor.killswitch = self.killswitch
        # Session.stop() leaves a freshness barrier. Capture the next frame
        # immediately instead of waiting for a potentially slow FPS tick.
        if (self.session.fresh_after is not None and self.capture is not None
                and self.loop is not None and not self.closed):
            task = self.loop.create_task(self.capture_once())
            self.capture_refresh_tasks.add(task)
            task.add_done_callback(self.capture_refresh_tasks.discard)

    async def interrupt(self, scope="user"):
        released = self.invalidate_input(scope)
        protocol_scope = "escape" if scope == "escape" else "user-input"
        cmd_id = getattr(self.session, "cmd_id", None)
        cmd_ids = [cmd_id] if isinstance(cmd_id, str) and self.action_task is not None else []
        await self.session.receive(json.dumps(dict(type="computer.input.nack", data=dict(
            scope=protocol_scope, cmd_ids=cmd_ids, released=released))))
        self.events.log("Paused by user input. Held keys and mouse buttons released.")

    async def send(self, message):
        """WebSocket-shaped transport; dispatch never waits for its own ACK."""
        if self.closed:
            return
        if isinstance(message, bytes):
            kind, _ts, _seq = HEADER.unpack_from(message)
            if kind == 3 and self.speech:
                self._audio().play_pcm(message[HEADER.size:])
            return
        event = json.loads(message)
        kind, data = event["type"], event["data"]
        self.events.emit("protocol", event=event)
        if kind == "session.mode.updated":
            self.events.emit("mode", mode=data.get("mode"))
        if kind == "computer.commands":
            lines = [item.get("line", "") for item in data.get("cmds", []) if isinstance(item, dict)]
            if lines:
                self.events.emit("step", line="\n".join(lines), mode=self.session.mode, state="working")
        if kind == "confirm.request":
            self.events.emit("confirm", id=data["confirm_id"], action=data.get("summary", ""),
                reason="Approve this action to continue.")
        elif kind in ("computer.commands", "ax.query"):
            await self.outbound.put((event, self.epoch))
        elif kind == "computer.label.updated" and data.get("label") in ("Paused", "Listening"):
            if self.executor is not None:
                self.executor.release_all()
        elif kind == "say" and self.speech:
            self._audio().speak(data.get("text", ""), voice=self.speech_voice, cfg=self._speech_config())
        elif kind == "error":
            self.events.log(data.get("message", "Task failed"))

    async def _dispatch(self):
        while True:
            event, epoch = await self.outbound.get()
            if event["type"] == "ax.query":
                data = await self._query_ax()
                data["query_id"] = event["data"]["query_id"]
                await self.session.receive(json.dumps(dict(type="ax.result", data=data)))
                continue
            for item in _commands_with_frame_seq(event):
                self.action_task = asyncio.create_task(self.execute(item, epoch=epoch))
                try:
                    result = await self.action_task
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                    result = dict(cmd_id=item.get("cmd_id", ""), ok=False,
                        at=self.session.clock.now(), error="interrupted")
                except Exception as exc:
                    result = dict(cmd_id=item.get("cmd_id", ""), ok=False,
                        at=self.session.clock.now(), error=str(exc)[:300])
                finally:
                    self.action_task = None
                if self.executor is not None:
                    await self.session.receive(json.dumps(dict(
                        type="client.state", data=await self._client_state()
                    )))
                await self.session.receive(json.dumps(dict(type="computer.command.results", data=dict(results=[result]))))

    async def capture_once(self):
        started = self.session.clock.now()
        try:
            value = await self.capture_lane.call(self.capture.frame)
            if value is None:
                raise RuntimeError(self.capture.last_error or "Target window is minimized, closed or unavailable")
            width, height = value["width"], value["height"]
            x, y, rw, rh = region = value["region"]
            geometry = DisplayGeometry(value["display"], x, y, rw, rh, 1.0)
            previous = self.session.ring.newest()
            frame = self.session.ring.push(Frame(value["jpeg"], width, height, started, display=geometry,
                changed=previous is None or previous.jpeg != value["jpeg"],
                meta=dict(region=region, display=value["display"], windows=value["windows"])))
            self.frames[frame.seq] = frame
            while len(self.frames) > 32:
                self.frames.popitem(last=False)
            self.capture_error = None
            context = dict(region=region, width=width, height=height, display=value["display"])
            if context != self._last_frame_event:
                self.events.emit("frame", **context)
                self._last_frame_event = context
            await self._read_elements(frame)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = "Screen capture paused: " + (str(exc) or type(exc).__name__)
            if message != self.capture_error:
                self.capture_error = message
                self.events.log(message)
                await self.session.live_stop()
                await self.session.stop()

    async def _capture_loop(self):
        while not self.closed:
            await asyncio.sleep(1 / max(0.2, min(15, self.cfg.fps)))
            await self.capture_once()

    async def _read_elements(self, frame):
        try:
            front = await self.ax_lane.call(self.targets.frontmost_target)
        except Exception as exc:
            self.events.log(f"Accessibility unavailable: {exc}")
            front = None
        state = await self._client_state(front=front)
        if state != self._last_state:
            await self.session.receive(json.dumps(dict(type="client.state", data=state)))
            self._last_state = state
        if self.target is None:
            return
        try:
            target_valid = await self.ax_lane.call(self.targets.validate_target, self.target)
        except Exception as exc:
            self.events.log(f"Accessibility unavailable: {exc}")
            return
        if not target_valid:
            raise RuntimeError("The selected process exited; select the application again")
        try:
            elements = await self.ax_lane.call(
                self.ax.elements, self.target, frame.meta["region"], [frame.width, frame.height]
            )
            data = dict(
                table=f"win_{frame.seq}", frame_seq=frame.seq,
                frame=[frame.width, frame.height], elements=elements,
            )
            table = parse_table(data)
        except Exception as exc:
            self.events.log(f"Accessibility unavailable: {exc}")
            return
        self.tables[table.table] = (table, self.target, frame.meta["region"])
        # The planner can still be using any retained frame. Eight tables
        # expire after only two seconds at the default capture rate, before
        # even a valid five-second command has returned from its model.
        for table_id in list(self.tables):
            if self.tables[table_id][0].frame_seq not in self.frames:
                del self.tables[table_id]
        await self.session.receive(json.dumps(dict(type="ax.elements", data=data)))

    async def _client_state(self, *, front=None):
        """Build a schema-valid state update, including the physical pointer."""
        if front is None:
            front = self.session.state.get("frontmost_app")
        try:
            from .capture.displays import cursor_position

            point = await self.capture_lane.call(cursor_position, timeout=2)
            if point is not None:
                self._pointer = {"x": float(point[0]), "y": float(point[1])}
        except Exception:
            pass
        if isinstance(front, str) or front is None:
            frontmost = front if isinstance(front, str) else None
        else:
            frontmost = front.name if front and (self.target is None or front == self.target) else None
        return dict(
            held=list(self.executor.held.keys) if self.executor else [],
            frontmost_app=frontmost,
            pointer=dict(self._pointer),
        )

    async def _query_ax(self):
        frame = self.session.ring.newest()
        if frame is None or self.capture_error:
            return dict(elements=[])
        try:
            target = self.target or await self.ax_lane.call(self.targets.frontmost_target)
            if target is None:
                return dict(elements=[], frame=[frame.width, frame.height])
            elements = await self.ax_lane.call(self.ax.elements, target, frame.meta["region"], [frame.width, frame.height])
            wins = await self.ax_lane.call(self.targets.target_windows, target)
            m = Mapping.for_frame(frame)
            windows = [[round((w["x"] - m.origin_x) * frame.width / m.width_pt),
                round((w["y"] - m.origin_y) * frame.height / m.height_pt),
                round(w["w"] * frame.width / m.width_pt), round(w["h"] * frame.height / m.height_pt)] for w in wins]
            return dict(app=target.name, elements=elements, windows=windows, frame=[frame.width, frame.height])
        except Exception as exc:
            self.events.log(f"Accessibility unavailable: {exc}")
            return dict(elements=[], frame=[frame.width, frame.height])

    def _executor(self, drive):
        if self.executor is None or self.executor.live != drive:
            if self.executor is not None:
                self.executor.release_all()
            self.executor = Executor(self.backend_factory(drive), self.session.clock, self.killswitch, live=drive)
        return self.executor

    async def execute(self, item, *, epoch=None):
        reply = dict(cmd_id=item.get("cmd_id", ""), ok=False, at=self.session.clock.now())
        epoch = self.epoch if epoch is None else epoch

        def deny(error):
            reply["error"] = error
            return reply

        mode = item.get("mode")
        if mode != self.session.mode or mode not in self.session.modes:
            return deny("mode_unavailable")
        self.session.validate_mode(mode)
        if epoch != self.epoch or self.killswitch.stopped or self.capture_error:
            return deny("interrupted")
        frame = self.frames.get(item.get("frame_seq", item.get("seq")))
        if frame is None or self.session.clock.now() - frame.t > 5:
            return deny("stale_target")
        latest = self.session.ring.newest()
        if latest is None or frame.meta["region"] != latest.meta["region"]:
            return deny("stale_target")
        reference = item.get("element")
        binding = self.tables.get(reference.get("table")) if isinstance(reference, dict) else None
        table = binding[0] if binding else None
        if isinstance(reference, dict) and binding is None:
            return deny("stale_target")
        cmd = parse_line(item.get("line", ""), width=frame.width, height=frame.height, elements=table)
        if not isinstance(cmd, Command):
            return deny("bad_command")
        if cmd.verb in ELEMENT_REF_VERBS:
            if not binding or cmd.args["el"] != reference.get("n") or table.frame_seq not in self.frames:
                return deny("stale_target")
            if not table.fits(frame.width, frame.height) or binding[1] != self.target or binding[2] != frame.meta["region"]:
                return deny("stale_target")
        if mode == "guide" and cmd.verb not in GUIDE_VERBS:
            return deny("guide_mode")
        if self.target is not None:
            if not await self.ax_lane.call(self.targets.validate_target, self.target):
                return deny("invalid_target")
            if mode == "drive" and cmd.verb in MUTATING and cmd.verb != "open":
                if await self.ax_lane.call(self.targets.frontmost_target) != self.target:
                    return deny("off_target_app")
                if not await self.ax_lane.call(self._points_on_target, cmd, frame):
                    return deny("off_target_app")
        if epoch != self.epoch or self.killswitch.stopped:
            return deny("interrupted")
        if cmd.verb in {"point_at", "el_point"}:
            if cmd.verb == "el_point":
                el = cmd.args["element"]
                x, y = el["x"] + el["w"] // 2, el["y"] + el["h"] // 2
            else:
                x, y = cmd.args["x"], cmd.args["y"]
            gx, gy = Mapping.for_frame(frame).to_global(x, y)
            self.events.emit("guide", x=gx, y=gy, label=cmd.args.get("label", ""))
        elif cmd.verb in {"circle", "arrow", "highlight", "clear"}:
            self.events.emit("ink", shape=cmd.verb, params=cmd.args, color="#4285ff", ttl_ms=6000,
                region=frame.meta["region"], frame_size=[frame.width, frame.height])
        elif cmd.verb == "open":
            from .act import open_win

            try:
                target = open_win.resolve_open_target(cmd.args.get("text", ""))
                if mode != "dry-run":
                    allowed, _ = self.action_gate.perform(
                        epoch,
                        lambda: open_win.launch_open_target(target, no_activate=mode == "background"),
                    )
                    if not allowed:
                        return deny("interrupted")
                if mode == "dry-run":
                    reply["observed"] = {"planned_open": target.as_dict()}
                else:
                    reply["observed"] = {
                        "open": target.kind,
                        "opened_app": cmd.args.get("text", target.path),
                    }
            except Exception as exc:
                return deny(str(exc) or type(exc).__name__)
        elif mode == "dry-run":
            if cmd.verb not in ELEMENT_VERBS:
                result = await self._executor(False).execute(cmd, frame)
                if result.error:
                    return deny(result.error)
        elif cmd.verb in MUTATING or cmd.verb in {"move", "release"}:
            if mode == "background":
                result = await self.ax_lane.call(self._background, epoch, cmd, frame)
                if result.get("ok") is not True:
                    return deny(result.get("error", "background_unsupported"))
            elif cmd.verb in ELEMENT_VERBS:
                result = await self.ax_lane.call(self._element_action, epoch, cmd)
                if result.get("ok") is not True:
                    return deny(result.get("error", "stale_target"))
            else:
                result = await self._executor(True).execute(cmd, frame)
                if result.error:
                    return deny(result.error)
        elif cmd.verb == "wait":
            await self._executor(mode == "drive").execute(cmd, frame)
        if epoch != self.epoch or self.killswitch.stopped:
            return deny("interrupted")
        reply.update(ok=True, at=self.session.clock.now())
        self.events.emit("step", line=cmd.raw, mode=mode, ok=True)
        return reply

    def _points_on_target(self, cmd, frame):
        """A foreground target still does not own the rest of the display."""
        a = cmd.args
        points = [(a[x], a[y]) for x, y in (("x", "y"), ("x1", "y1"), ("x2", "y2")) if x in a and y in a]
        if not points:
            return True
        windows = self.targets.target_windows(self.target)
        mapping = Mapping.for_frame(frame)
        for x, y in points:
            gx, gy = mapping.to_global(x, y)
            if not any(w["x"] <= gx < w["x"] + w["w"] and w["y"] <= gy < w["y"] + w["h"] for w in windows):
                return False
            # The real API also detects another app's topmost window covering
            # the target. Injected test APIs may implement the same predicate.
            check = getattr(self.targets, "owns_point", None)
            if check is not None and not check(self.target, gx, gy):
                return False
        return True

    def _background(self, epoch, cmd, frame):
        if epoch != self.epoch or self.killswitch.stopped:
            return dict(ok=False, error="interrupted")
        return self.ax.background(self.target, cmd, frame.meta["region"], [frame.width, frame.height],
            perform=lambda callback: self.action_gate.perform(epoch, callback))

    def _element_action(self, epoch, cmd):
        if epoch != self.epoch or self.killswitch.stopped:
            return dict(ok=False, error="interrupted")
        return self.ax.act(self.target, cmd.args["element"], cmd.verb, cmd.args.get("text", ""),
            perform=lambda callback: self.action_gate.perform(epoch, callback))

    def _audio(self):
        if self.audio is None:
            factory = self.audio_factory
            if factory is None:
                from .windows_audio import WindowsAudio
                factory = WindowsAudio
            self.audio = factory(lambda pcm: self.loop.call_soon_threadsafe(self._feed_audio, pcm),
                lambda error: self.events.log(f"Audio: {error}"))
        return self.audio

    def _speech_config(self):
        return dict(
            engine=self.speech_voice,
            voice=self.tts_voice or None,
            rate=self.speech_rate,
            enabled=self.speech,
            api_key=lambda vendor: self.cfg.api_key(vendor),
            key_envs=self.cfg.key_envs,
            base_url=lambda vendor: self.cfg.base_urls.get(vendor),
        )

    def _feed_audio(self, pcm):
        if not self.closed:
            try:
                if getattr(self, "voice_vad", None) is not None and self.session.live is None:
                    for event in self.voice_vad.feed(pcm):
                        if event.kind == "end" and not (self.session.transcription and not self.session.transcription.done()):
                            self.session.transcription = asyncio.create_task(self.session.listen(event.pcm))
                            self.changed.set()
                    return
                self.session.media(HEADER.pack(2, self.session.clock.now(), 0) + pcm)
            except ValueError as exc:
                self.events.log(str(exc))

    @staticmethod
    async def _cleanup(*actions):
        failure = None
        for action in actions:
            if action is None:
                continue
            try:
                await action()
            except BaseException as exc:
                if failure is None:
                    failure = exc
        if failure is not None:
            raise failure

    async def handle(self, message):
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            raise ValueError("Invalid desktop message")
        kind = message.get("type")
        if kind == "stop":
            await self._cleanup(
                self.session.live_stop,
                self.audio.stop_input if self.audio is not None else None,
                self.session.stop,
            )
        elif kind == "confirm":
            await self.session.receive(json.dumps(dict(type="confirm.reply", data=dict(
                confirm_id=message.get("id"), approved=message.get("approved") is True))))
        elif kind in {"text", "start"}:
            await self.session.start(message.get("text", ""), provider=message.get("provider"), decider=message.get("decider"))
        elif kind == "set_mode":
            await self.session.stop()
            self.session.consent = message.get("drive_consent") is True
            await self.session.call("set_mode", mode=message.get("mode"))
        elif kind in {"task.activate", "task.dismiss", "task.finish"}:
            await self.session.receive(json.dumps(dict(type=kind, data=dict(task_id=message.get("task_id")))))
        elif kind == "audio.start":
            self.voice_vad = None
            self.session.audio.clear()
            if not await self._audio().start_input():
                raise ValueError("Microphone is unavailable; check Windows microphone privacy and the selected device")
        elif kind == "audio.end":
            async def submit_audio():
                await asyncio.sleep(0)
                if self.session.audio:
                    from .capture.displays import cursor_position

                    data = {}
                    try:
                        pointer = await self.capture_lane.call(cursor_position)
                        if pointer is not None:
                            data = {"pointer": {"x": pointer[0], "y": pointer[1]}}
                    except Exception:
                        pass
                    await self.session.receive(json.dumps(dict(type="input.audio.end", data=data)))

            await self._cleanup(self._audio().stop_input, submit_audio)
        elif kind == "live.start":
            self.voice_vad = None
            await self.session.live_start(message.get("provider"))
            try:
                if not await self._audio().start_input():
                    raise ValueError("Microphone is unavailable")
            except BaseException:
                await self.session.live_stop()
                raise
        elif kind == "voice.start":
            from .audio.vad import EnergyVAD
            self.voice_vad = EnergyVAD(rate=24000)
            if not await self._audio().start_input():
                raise ValueError("Microphone is unavailable")
        elif kind == "live.stop":
            await self._cleanup(
                self.audio.stop_input if self.audio is not None else None,
                self.session.live_stop,
            )
        elif kind == "speech":
            if type(message.get("enabled")) is not bool:
                raise ValueError("invalid speech setting")
            self.speech = message["enabled"]
            if not self.speech and self.audio is not None:
                self.audio.interrupt()
        else:
            raise ValueError("Unknown desktop message")

    async def close(self):
        if self.closed:
            return
        self.invalidate_input("Session closed")
        await self._rollback_open()
        from .providers._http import aclose_all
        await aclose_all()
