"""Run Freefall against a fresh Anchor Browser instead of the local desktop."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from io import BytesIO
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from PIL import Image

from freefall.act.executor import ExecResult, Executor
from freefall.act.interrupt import UserInputMonitor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.gate import ChangeGate, downscale, encode_jpeg
from freefall.capture.ring import FrameRing
from freefall.cli import _vendor_has_key, watch_user_input
from freefall.clock import SessionClock
from freefall.config import Config, ConfigError, load_config, split_spec
from freefall.decide import get_decider
from freefall.open_links import link_error
from freefall.providers import get_provider
from freefall.providers._http import aclose_all
from freefall.safety import KillSwitch, SafetyGate, terminal_confirm
from freefall.safety.acting import AgentActing
from freefall.safety.terminal import ask_line
from freefall.types import DisplayGeometry, Frame


class BrowserError(RuntimeError):
    pass


async def request(client: httpx.AsyncClient, method: str, path: str, **kwargs) -> httpx.Response:
    try:
        response = await client.request(method, path, **kwargs)
    except (httpx.HTTPError, UnicodeError):
        raise BrowserError("Anchor Browser connection failed") from None
    if not response.is_success:
        raise BrowserError(f"Anchor Browser returned HTTP {response.status_code}")
    return response


@asynccontextmanager
async def browser_session(client: httpx.AsyncClient, url: str):
    response = await request(
        client,
        "POST",
        "sessions",
        json={
            "session": {
                "initial_url": url,
                "domain_allowlist": [urlsplit(url).hostname],
                "recording": {"active": False},
                "scoped_access": {"active": True},
                "timeout": {"max_duration": 5},
            },
            "browser": {"viewport": {"width": 1280, "height": 800}},
        },
    )
    try:
        session_id = UUID(str(response.json()["data"]["id"]))
    except (KeyError, TypeError, ValueError):
        raise BrowserError("Invalid session ID. Check https://app.anchorbrowser.io/sessions") from None
    path = f"sessions/{session_id}"
    try:
        yield path
    finally:
        try:
            await request(client, "DELETE", path)
        except BrowserError:
            print("Could not confirm shutdown. Check https://app.anchorbrowser.io/sessions", file=sys.stderr)


def browser_action(result: ExecResult) -> tuple[str, dict]:
    cmd = result.command
    args = cmd.args
    if cmd.verb in {"move", "click", "double", "scroll"}:
        # Executor has already mapped screenshot coordinates to the full display.
        move = result.events[0]
        if move.x is None or move.y is None:
            raise BrowserError("Missing browser coordinates")
        point = {"x": int(move.x), "y": int(move.y)}
        if cmd.verb == "move":
            return "mouse/move", point
        if cmd.verb == "scroll":
            return "scroll", {**point, "deltaX": args["dx"], "deltaY": args["dy"]}
        count = 2 if cmd.verb == "double" else args["count"]
        if count in (1, 2):
            path = "mouse/click" if count == 1 else "mouse/doubleClick"
            return path, {**point, "button": args.get("button", "left")}
    if cmd.verb == "type" and args["text"].isprintable():
        return "keyboard/type", {"text": args["text"]}
    if cmd.verb == "press" and len(args["keys"]) == 1:
        key = args["keys"][0]
        if key in {"return", "tab", "escape", "left", "right", "up", "down"}:
            return "keyboard/shortcut", {"keys": [key]}
    raise BrowserError(f"Unsupported browser command: {cmd.verb}")


class BrowserExecutor(Executor):
    def __init__(self, client: httpx.AsyncClient, path: str, live: bool, stop: KillSwitch):
        super().__init__(DryRunBackend(), SessionClock(), stop, live=live)
        self.client = client
        self.path = path
        self.ring = FrameRing()
        self.changes = ChangeGate()

    async def _post_events(self, res: ExecResult) -> None:
        if res.command.verb == "wait":
            return await super()._post_events(res)
        try:
            endpoint, body = browser_action(res)
            if not self.live:
                return await super()._post_events(res)
            if self.killswitch.stopped:
                raise BrowserError("Stopped before sending input")
            # One request per approved command. Never retry a possibly delivered click.
            response = await request(self.client, "POST", f"{self.path}/{endpoint}", json=body)
            try:
                if response.json()["data"]["status"] != "success":
                    raise BrowserError("Anchor Browser rejected the command")
            except (KeyError, TypeError, ValueError):
                raise BrowserError("Missing browser acknowledgement") from None
        except BrowserError as exc:
            res.events.clear()
            res.error = str(exc)
            self.killswitch.trigger(res.error)

    async def capture(self) -> None:
        t = self.clock.now()
        response = await request(self.client, "GET", f"{self.path}/screenshot", timeout=5)
        try:
            with Image.open(BytesIO(response.content), formats=["PNG"]) as image:
                if image.width > 4096 or image.height > 4096:
                    raise BrowserError("Unexpected browser display size")
                display = DisplayGeometry(0, 0, 0, image.width, image.height, 1)
                previous = self.ring.newest()
                if previous and previous.display != display:
                    raise BrowserError("Browser display changed size")
                shot = downscale(image, 1280)
                keep, changed, score = self.changes.check(shot, t)
                if keep:
                    self.ring.push(
                        Frame(encode_jpeg(shot), *shot.size, t, display=display, changed=changed, diff=score)
                    )
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            raise BrowserError("Invalid browser screenshot") from None

    async def watch(self) -> None:
        try:
            while not self.killswitch.stopped:
                await asyncio.sleep(0.5)
                await self.capture()
        except BrowserError as exc:
            self.killswitch.trigger(str(exc))
        except Exception:
            self.killswitch.trigger("Browser capture failed")
            raise

    async def plan(self, brain: Brain, text: str) -> int:
        await self.capture()
        watcher = asyncio.create_task(self.watch()) if self.live else None
        try:
            result = await brain.run(text)
        finally:
            if watcher:
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher
        print(f"{result.status}: {result.error or result.summary or ''}")
        ok = {"done", "asked"} if self.live else {"done", "asked", "max_turns", "unverified"}
        return 0 if result.status in ok else 1


def confirm_connection(cfg: Config, url: str, text: str, live: bool) -> str:
    key = os.environ.get("ANCHOR_API_KEY", "").strip()
    if not key:
        raise BrowserError("Set ANCHOR_API_KEY before connecting")
    if not url.lower().startswith("https://") or url != url.strip() or link_error(url):
        raise BrowserError("Use a public HTTPS URL without embedded credentials")
    if not text.strip():
        raise BrowserError("Provide a non-empty task")
    if live and split_spec(cfg.provider)[0] == "fake":
        raise BrowserError("Scripted providers are dry-run only")
    if not _vendor_has_key(cfg, cfg.provider):
        raise BrowserError("Set the API key for your Freefall model")
    if not _vendor_has_key(cfg, cfg.decider):
        cfg.decider = "local"
    print(f"Anchor Browser will visit {urlsplit(url).hostname} in a billable session, including in dry-run.")
    print(f"Browser screenshots go to {cfg.provider} and {cfg.decider}. No local screen is captured.")
    if live:
        print(
            "LIVE: input goes to the remote browser. Watch at https://app.anchorbrowser.io/sessions. Esc twice stops."
        )
    mode = "live" if live else "preview"
    if not sys.stdin.isatty() or ask_line(f"Type '{mode}' to continue: ").strip() != mode:
        raise BrowserError("Aborted before connecting")
    return key


async def connect(cfg: Config, url: str, text: str, live: bool) -> int:
    key = confirm_connection(cfg, url, text, live)
    provider = get_provider(cfg.provider, cfg)
    decider = get_decider(cfg.decider, cfg)
    async with (
        AsyncExitStack() as stack,
        httpx.AsyncClient(
            base_url="https://api.anchorbrowser.io/v1/",
            headers={"anchor-api-key": key},
            timeout=20,
            follow_redirects=False,
        ) as client,
    ):
        stop = KillSwitch()
        monitor = None
        if live:
            monitor = UserInputMonitor(stop).start()
            stack.callback(monitor.stop)
            if monitor.error:
                raise BrowserError("Live input requires the Esc and user-input monitor")
        stack.push_async_callback(aclose_all)
        async with browser_session(client, url) as path:
            browser = BrowserExecutor(client, path, live, stop)
            brain = Brain(
                provider=provider,
                decider=decider,
                ring=browser.ring,
                executor=browser,
                clock=browser.clock,
                gate=SafetyGate(decider, live=live, confirm=terminal_confirm, platform="linux"),
                config=BrainConfig(
                    platform="linux",
                    dry_run=not live,
                    max_turns=cfg.turns_for("drive") if live else 1,
                    max_seconds=cfg.max_seconds,
                    max_tokens=cfg.max_tokens,
                    coordinate_space=cfg.coordinate_space,
                    draw=False,
                ),
            )
            stack.callback(brain.tasks.close)
            brain.hints.append(
                "Only the remote browser is available. Stay on the initial site. Use move, click, double, scroll, "
                "single-line type and single Return, Tab, Escape or arrow keys. No shortcuts, holds or drags. "
                "Stop and ask the user at a login or access challenge."
            )
            if monitor:
                monitor.on_user_input = watch_user_input(brain, browser, asyncio.get_running_loop())
                brain.user_idle = monitor.idle_for
            return await browser.plan(brain, text)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--url", required=True, help="Public HTTPS page to open, even in dry-run")
    parser.add_argument("--text", required=True, help="Task for Freefall")
    parser.add_argument("--provider", help="Freefall vision model, e.g. ollama:llava")
    parser.add_argument("--decider", help="Freefall decision model")
    parser.add_argument("--live", action="store_true", help="Allow remote input after confirmation")
    args = parser.parse_args()
    try:
        cfg = load_config(overrides={"provider": args.provider, "decider": args.decider})
        return asyncio.run(connect(cfg, args.url, args.text, args.live))
    except (BrowserError, ConfigError, AgentActing) as exc:
        print(exc, file=sys.stderr)
        return 2
    except (EOFError, OSError, KeyboardInterrupt):
        print("Stopped.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
