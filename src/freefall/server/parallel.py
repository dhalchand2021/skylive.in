"""The parallel screen: a virtual display from Agent Screen (agentscreen.app) where
Freefall works while the user keeps their own screen, pointer and keyboard focus.

Agent Screen takes the pictures and posts the input, through its MCP server.
Nothing here posts an OS event, so no input can reach the user's own screen.
Tested with Agent Screen 0.1.55.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import plistlib
import re
import threading
from datetime import timedelta
from pathlib import Path

from PIL import Image

from ..act.events import SCROLL_PX_PER_LINE, HeldState, OSEvent
from ..act.executor import INPUT_VERBS, ExecResult, Executor
from ..act.keys import MODIFIERS
from ..act.mapping import Mapping
from ..act.quartz import DryRunBackend
from ..types import DisplayGeometry

AGENT_SCREEN = Path("/Applications/Agent Screen.app/Contents/MacOS/AgentScreen")
# The folders the app looks in (OpenTarget.appDirectories).
APP_DIRS = (
    "/Applications",
    "/Applications/Utilities",
    "/System/Applications",
    "/System/Applications/Utilities",
    "~/Applications",
)
BROWSER = "Google Chrome"  # links open in Agent Screen's own Chrome profile, never the user's
CALL_TIMEOUT_S = 700  # Agent Screen can hold a call for 600 s while the user controls the screen
START_TIMEOUT_S = 30
HELP_TIMEOUT_S = 600  # how long a question to the user stays open
TYPE_CHUNK = 100  # about half a second of typing, so a stop takes effect soon
CLICKS = {
    ("left", 1): "left_click",
    ("left", 2): "double_click",
    ("left", 3): "triple_click",
    ("right", 1): "right_click",
    ("middle", 1): "middle_click",
}
MODS = {"cmd": "cmd", "shift": "shift", "option": "alt", "control": "ctrl"}
KEYS = {
    "return": "Return",
    "tab": "Tab",
    "space": "space",
    "delete": "BackSpace",
    "forwarddelete": "Delete",
    "escape": "Escape",
    "home": "Home",
    "end": "End",
    "pageup": "Page_Up",
    "pagedown": "Page_Down",
    "left": "Left",
    "right": "Right",
    "up": "Up",
    "down": "Down",
    **{f"f{n}": f"F{n}" for n in range(1, 13)},
}
# Agent Screen reports these as done, but they have no effect there.
NO_EFFECT = {"c", "v", "x", "z", "b", "i", "u"}
UNSUPPORTED = "parallel_unsupported"  # dispatch.RECOVERY_HINTS


class ScreenError(RuntimeError):
    pass


class ParallelScreen:
    """One Agent Screen session with one display. Calls are safe from any thread."""

    def __init__(self):
        if not AGENT_SCREEN.exists():
            raise ScreenError(
                "The parallel screen needs Agent Screen. Install it from agentscreen.app, then try again."
            )
        self.ended = False
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, name="agent-screen", daemon=True).start()
        ready = threading.Event()
        self._task = asyncio.run_coroutine_threadsafe(self._run(ready), self.loop)
        self._task.add_done_callback(lambda _: (ready.set(), self.loop.stop()))
        try:
            if not ready.wait(START_TIMEOUT_S):
                raise TimeoutError
            if self._task.done():
                raise ScreenError("Agent Screen did not start. Open it, then try again.") from self._task.exception()
            info = json.loads(self.submit("create_display", title="Freefall").result(START_TIMEOUT_S)[0])
        except BaseException as exc:
            self.close()
            if isinstance(exc, TimeoutError):
                raise ScreenError("Agent Screen did not answer. Open it, then try again.") from None
            raise
        self.id = info["display_id"]
        self.url = info["preview_url"]
        # The origin is the screen's own corner: Agent Screen takes coordinates on this display only.
        self.geometry = DisplayGeometry(self.id, 0.0, 0.0, info["width"], info["height"], info["scale"], False)

    async def _run(self, ready):
        self._main = asyncio.current_task()
        try:
            await self._serve(ready)
        finally:
            self.ended = True
            calls = asyncio.all_tasks() - {asyncio.current_task()}
            for c in calls:
                c.cancel()
            await asyncio.gather(*calls, return_exceptions=True)

    async def _serve(self, ready):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(command=str(AGENT_SCREEN), args=["mcp"])
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            self.session = session
            ready.set()
            await asyncio.Event().wait()  # until close() cancels it

    def submit(self, tool: str, **args):
        async def run():
            from anyio import BrokenResourceError, ClosedResourceError
            from mcp.shared.exceptions import McpError
            from mcp.types import CONNECTION_CLOSED

            request = self.session._request_id  # the id call_tool takes; the SDK sends no cancel message itself
            timeout = timedelta(seconds=CALL_TIMEOUT_S)
            try:
                return self.check(await self.session.call_tool(tool, args, read_timeout_seconds=timeout))
            except asyncio.CancelledError:
                if not self.ended:
                    self._cancel(request)
                raise
            except (ClosedResourceError, BrokenResourceError, McpError) as exc:
                if isinstance(exc, McpError) and exc.error.code != CONNECTION_CLOSED:
                    raise
                self.close()
                raise ScreenError("The parallel screen stopped. Your next request opens a new one.") from exc

        if self.ended:
            raise ScreenError("The parallel screen ended. Your next request opens a new one.")
        return asyncio.run_coroutine_threadsafe(run(), self.loop)

    def _cancel(self, request):
        from mcp.types import CancelledNotification, CancelledNotificationParams, ClientNotification

        note = CancelledNotification(params=CancelledNotificationParams(requestId=request))
        asyncio.run_coroutine_threadsafe(self.session.send_notification(ClientNotification(note)), self.loop)

    def call(self, tool: str, **args) -> tuple[str, bytes | None]:
        return self.submit(tool, **args).result(CALL_TIMEOUT_S + 10)

    def computer(self, **args):
        return self.submit("computer", display_id=self.id, screenshot=False, **args)

    def withdraw(self):
        """Drop input Agent Screen still holds: it would run up to 10 minutes later by itself."""
        if not self.ended:
            self.submit("input_queue", display_id=self.id, action="done")

    def check(self, result) -> tuple[str, bytes | None]:
        text = "\n".join(c.text for c in result.content if c.type == "text")
        if result.isError:
            if text.startswith("ended:"):  # the user closed it: the next task opens a new one
                self.ended = True
                raise ScreenError("The parallel screen was closed. Your next request opens a new one.")
            raise ScreenError(text)
        if "input_pending" in text:  # queued for later or for the user's real pointer: not done
            raise ScreenError(f"not done: {text}")
        return text, next((base64.b64decode(c.data) for c in result.content if c.type == "image"), None)

    def close(self):
        self.ended = True
        # Once only: a second cancel would cut off the cleanup that ends the process.
        self.loop.call_soon_threadsafe(lambda: self._main.cancelling() or self._main.cancel())


class ParallelScreens:
    """Keeps the one parallel screen, so its apps stay open when the user
    switches back and forth. A screen that ended is replaced."""

    def __init__(self, make=ParallelScreen):
        self.make = make
        self.screen = None
        self.lock = threading.Lock()

    def get(self):
        with self.lock:
            if self.screen is not None and self.screen.ended:
                self.screen.close()
                self.screen = None
            if self.screen is None:
                self.screen = self.make()
            return self.screen


class ScreenCapture:
    """A capture backend (capture/backends.py) for the parallel screen."""

    name = "agent-screen"

    def __init__(self, screen):
        self.screen = screen

    def grab(self, display, max_edge):
        _, data = self.screen.call("computer", display_id=self.screen.id, action="screenshot")
        if data is None:
            raise ScreenError("Agent Screen returned no screenshot")
        image = Image.open(io.BytesIO(data)).convert("RGB")
        image.thumbnail((max_edge, max_edge))
        return image


def translate(cmd, mapping: Mapping, held: HeldState) -> list[dict]:
    """One command -> Agent Screen `computer` calls. Updates `held`. ValueError if it cannot run there."""
    v, a = cmd.verb, cmd.args

    def at(x="x", y="y"):
        return list(mapping.to_global(a[x], a[y]))

    def chord(keys) -> str:
        bad = [k for k in keys if k not in MODS and k not in KEYS and len(k) != 1]
        if bad:
            raise ValueError(f"no key {'+'.join(bad)}")
        return "+".join(MODS.get(k) or KEYS.get(k) or k for k in keys)

    held_mods = {"text": chord(held.keys)} if held.keys else {}
    if v == "move":
        return [{"action": "mouse_move", "coordinate": at()}]
    if v in {"click", "double"}:
        button, count = a.get("button", "left"), 2 if v == "double" else a.get("count", 1)
        if (button, count) not in CLICKS:
            raise ValueError(f"no {button} click x{count}")
        return [{"action": CLICKS[button, count], "coordinate": at(), **held_mods}]
    if v == "drag":
        return [
            {
                "action": "left_click_drag",
                "start_coordinate": at("x1", "y1"),
                "coordinate": at("x2", "y2"),
                **held_mods,
            }
        ]
    if v == "scroll":
        ways = ((a["dy"], "down" if a["dy"] > 0 else "up"), (a["dx"], "right" if a["dx"] > 0 else "left"))
        return [
            {
                "action": "scroll",
                "coordinate": at(),
                "scroll_direction": way,
                "scroll_amount": max(1, round(abs(delta) / SCROLL_PX_PER_LINE)),
                **held_mods,
            }
            for delta, way in ways
            if delta
        ]
    if v == "type":
        if held.keys:
            raise ValueError("typing with held keys")
        text = a["text"]
        return [{"action": "type", "text": text[i : i + TYPE_CHUNK]} for i in range(0, len(text), TYPE_CHUNK)]
    if v == "press":
        mods = list(dict.fromkeys([*held.keys, *(k for k in a["keys"] if k in MODIFIERS)]))
        mains = [k for k in a["keys"] if k not in MODIFIERS]
        if not mains:
            raise ValueError("only modifier keys")
        if "cmd" in mods and NO_EFFECT & set(mains):
            raise ValueError("copy, paste, undo and formatting shortcuts")
        return [{"action": "key", "text": chord([*mods, k])} for k in mains]
    if v == "hold" and a["key"] == "mouse":
        if a.get("button", "left") != "left":
            raise ValueError("only the left button can be held")
        if held.button:
            return []
        held.button = "left"
        return [{"action": "left_mouse_down"}]
    if v == "hold":
        if a["key"] not in MODS:
            raise ValueError("only cmd, shift, option and control can be held")
        if a["key"] not in held.keys:
            held.keys.append(a["key"])  # sent with the next click or key
        return []
    if v == "release":
        key, calls = a["key"], []
        if key in {"mouse", "all"} and held.button:
            calls = [{"action": "left_mouse_up"}]
        held.keys = [k for k in held.keys if key not in {k, "all"}]
        return calls
    raise ValueError(v)


def installed_app(name: str) -> str:
    """The app a spoken name means ("Chrome", "text edit"): Agent Screen takes only the exact one."""

    def key(s):
        return "".join(str(s).lower().removesuffix(".app").split())

    apps = [p for d in APP_DIRS for p in sorted(Path(d).expanduser().glob("*.app"))]
    for p in apps:
        if key(p.name) == key(name):
            return p.stem
    for p in apps:
        try:
            info = plistlib.loads((p / "Contents/Info.plist").read_bytes())
        except Exception:  # unreadable or malformed: some other app's problem
            continue
        if key(name) in (key(info.get("CFBundleName", "")), key(info.get("CFBundleDisplayName", ""))):
            return p.stem
    return name


def launch(name: str) -> dict:
    """`open "name"` -> Agent Screen launch_app arguments."""
    if re.match(r"https?://", name, re.IGNORECASE):
        return {"app": BROWSER, "open": name}
    if re.match(r"[a-z][a-z0-9+.-]*:", name, re.IGNORECASE):
        raise ValueError("only web links can be opened")
    return {"app": installed_app(name)}


class ScreenExecutor(Executor):
    """Runs commands on the parallel screen. Not live: a dry run, as everywhere."""

    def __init__(self, screen, clock, live: bool):
        super().__init__(DryRunBackend(), clock, live=live)
        self.screen = screen

    async def execute(self, cmd, frame) -> ExecResult:
        if not self.live or cmd.verb == "wait" or cmd.verb not in INPUT_VERBS | {"open", "copy"}:
            return await super().execute(cmd, frame)
        res = ExecResult(cmd)
        try:
            if cmd.verb == "open":
                await self._wait(
                    self.screen.submit("launch_app", display_id=self.screen.id, **launch(cmd.args["text"]))
                )
            else:
                for call in translate(cmd, Mapping.for_frame(frame), self.held):
                    await self._send(call)
        except ValueError as exc:
            res.error = f"{UNSUPPORTED}: {exc}"
        except ScreenError as exc:
            res.error = str(exc)
            self.let_go()
        except BaseException:
            self.let_go()
            raise
        res.posted_t = self.clock.now()
        res.injected = res.error is None
        return res

    async def _send(self, call: dict):
        if call["action"] == "left_mouse_down":
            self.pressed_at = self.pointer
        await self._wait(self.screen.computer(**call))
        if call["action"] == "left_mouse_up":
            self.held.button = self.pressed_at = None
        if "coordinate" in call:
            self.pointer = tuple(call["coordinate"])

    @staticmethod
    async def _wait(pending):
        try:
            return await asyncio.wrap_future(pending)
        except (ScreenError, asyncio.CancelledError):
            raise
        except Exception as exc:
            raise ScreenError(f"Agent Screen call failed: {exc}") from exc

    async def ask(self, reason: str) -> str | None:
        """Ask the user to step in on this screen: Agent Screen shows them a card and lets them
        take over. Its account of what they did or said, or None when nobody answered."""
        tool, args, answer = "request_help", {"reason": reason}, None
        until = self.clock.now() + HELP_TIMEOUT_S
        try:
            while answer is None and (left := until - self.clock.now()) >= 1:
                text, _ = await self._wait(
                    self.screen.submit(tool, display_id=self.screen.id, timeout_seconds=left, **args)
                )
                if re.search(r'"control":\s*"user"', text):  # no answer yet, or still in control
                    tool, args = "wait_for_control", {}
                    await asyncio.sleep(1)
                else:
                    answer = text
            return answer
        finally:
            if answer is None and not self.screen.ended:
                self.screen.submit("request_help", display_id=self.screen.id, withdraw=True)

    def let_go(self):
        self.screen.withdraw()
        self.release_all()

    def release_all(self) -> list[OSEvent]:
        back, self.pressed_at = self.pressed_at, None
        button, self.held.button = self.held.button, None
        self.held.keys.clear()
        if not button or not self.live or self.screen.ended:
            return []
        self.screen.computer(action="left_mouse_up", **({"coordinate": list(back)} if back else {}))
        return [OSEvent("mouse_up", *(back or (None, None)))]
