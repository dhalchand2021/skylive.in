"""One private brain per desktop task, paired with the native Windows client."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from freefall.audio.sources import mic_chunks
from freefall.commands import Command, parse_line
from freefall.config import Config, load_config, split_spec
from freefall.providers import VENDORS, chatgpt
from freefall.providers._http import aclose_all
from freefall.server import Hub, Session, listen, ws_logger
from freefall.server import routines

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class Request:
    text: str
    provider: str = "fake:demo"
    mode: str = "dry-run"
    target: str = ""
    decider: str = "local"
    stt: str = "whisper-local"
    language: str = ""
    live: str = ""
    speak: bool = False
    memory: str = ""
    saved: str = "[]"

    def __post_init__(self):
        if not self.text.strip() or len(self.text.encode()) > 65536:
            raise ValueError("Enter a task up to 64 KB.")
        if self.mode not in {"dry-run", "drive", "guide", "background"}:
            raise ValueError("Unknown mode.")
        if self.mode == "background" and not self.target.strip():
            raise ValueError("Choose a running app for Background mode.")
        if self.target and (not self.target.isprintable() or len(self.target) > 256):
            raise ValueError("Choose an app by executable name.")
        if split_spec(self.provider)[0] not in VENDORS:
            raise ValueError("Use a provider and model, for example ollama:gemma3.")
        if self.demo and (self.mode != "dry-run" or self.live or self.target):
            raise ValueError("Demo uses a simulated display in Dry run. Choose a real model for other modes.")

    @property
    def demo(self):
        return split_spec(self.provider)[0] == "fake"

    def config(self):
        if self.demo:
            return Config(provider="fake:demo", decider="local", stt="off", app_notes=False)
        return load_config(
            overrides=dict(
                provider=self.provider,
                decider=self.decider,
                stt=self.stt if self.live else "off",
                stt_language=self.language,
                live_provider=self.live or None,
                grounder="",
                pointer="",
                confirmations=True,
                risk_check="mutating",
            )
        )


def screen_point(point, size, region):
    x, y = point
    w, h = size
    if not (0 <= x < w and 0 <= y < h):
        return None
    left, top, width, height = region
    return round(left + x * width / w), round(top + y * height / h)


class DesktopSession(Session):
    def __init__(self, *args, request_spec, notify, **kwargs):
        super().__init__(*args, **kwargs)
        self.spec = request_spec
        self.notify = notify
        self.microphone = None
        self.memory = self.spec.memory[:4000]
        self.routines = routines.catalog({"routines": json.loads(self.spec.saved)})

    async def create(self, data):
        if self.owner and self.spec.target:
            data["capabilities"] = [*data.get("capabilities", []), "routines"]
        await super().create(data)

    async def request(self, key, kind, timeout, **data):
        if kind == "computer.commands" and len(data["cmds"]) == 1:
            item = data["cmds"][0]
            cmd = parse_line(item["line"])
            if isinstance(cmd, Command) and cmd.verb in {"arrow", "circle", "highlight", "clear"}:
                return {"ok": self.draw(cmd, item)}
            # Only requests have a matching reply. Emergency mouse releases
            # are sent directly via emit and must never wait for the UI.
            self.notify("activity", {"cmd_id": key, "line": item["line"]})
            reply = await super().request(key, kind, timeout, **data)
            ok = (reply or {}).get("ok") is True
            error = "" if ok else str((reply or {}).get("error") or "no acknowledgement")
            self.notify("result", {"cmd_id": key, "ok": ok, "error": error})
            return reply
        if kind != "confirm.request":
            return await super().request(key, kind, timeout, **data)
        # The desktop owns the prompt. A headless client's automatic refusal
        # must never race the user's response.
        future = asyncio.get_running_loop().create_future()
        timeout = min(timeout, 60)
        self.notify("confirm", (data["summary"], future, timeout))
        try:
            async with asyncio.timeout(timeout):
                return await future
        except TimeoutError:
            return False
        finally:
            self.notify("dismiss", future)

    def geometry(self, data):
        frame = next((f for f in self.ring.latest(self.cfg.ring_size) if f.seq == data.get("frame_seq")), None)
        if frame is None:
            return
        display = self.displays.get(frame.meta.get("display"))
        region = frame.meta.get("region")
        if not region and display:
            region = (*display["origin"], display["width_pt"], display["height_pt"])
        if region:
            return (frame.width, frame.height), region

    def draw(self, cmd, item):
        if cmd.verb == "clear":
            self.notify("clear", None)
            return True
        geometry = self.geometry(item)
        if not geometry:
            return False
        args = cmd.args
        if cmd.verb == "arrow":
            start = args["x1"], args["y1"]
            end = args["x2"], args["y2"]
        else:
            start = args["x"], args["y"]
            end = start[0] + args.get("w", args.get("r", 0)), start[1] + args.get("h", 0)
        a = screen_point(start, *geometry)
        size, _ = geometry
        b = screen_point((min(end[0], size[0] - 1), min(end[1], size[1] - 1)), *geometry)
        if not a or not b:
            return False
        self.notify("shape", (cmd.verb, a, b))
        return True

    def preview(self, data):
        target = data.get("target")
        if not target:
            return
        geometry = self.geometry(data)
        if geometry and target.get("x") is not None and target.get("y") is not None:
            point = screen_point((target["x"], target["y"]), *geometry)
            if point:
                self.notify("target", point)

    async def emit(self, kind, **data):
        if kind == "computer.safety.started":
            self.preview(data)
        elif kind == "computer.commands":
            for item in data["cmds"]:
                self.preview(item)
                self.notify("action", item["line"])
            if self.spec.demo and any(item["cmd_id"] in self.pending for item in data["cmds"]):
                # Let each preview register before the simulated client replies.
                await asyncio.sleep(0.5)
        elif kind in {
            "say",
            "error",
            "computer.label.updated",
            "task.updated",
            "live.state",
            "live.transcript",
            "live.activity",
        }:
            self.notify(kind, data)
        if self.spec.live and kind == "task.updated":
            # A delegated task finishing does not end the ongoing conversation.
            return
        await super().emit(kind, **data)
        # This client submits one request per connection. If startup fails
        # before a task is created there will be no terminal task update to
        # stop capture. End the session as soon as the error is delivered.
        if kind == "error" and data.get("code") == "bad_event":
            await self.ws.close(1008, "invalid desktop request")

    async def emit_media(self, kind, payload):
        if kind == 3 and payload:
            self.notify("audio", payload)

    async def receive(self, msg):
        if self.spec.live and isinstance(msg, str) and json.loads(msg)["type"] == "input.text.append":
            # The native client sends its initial request only after consent.
            self.microphone = asyncio.create_task(self.conversation())
            return
        await super().receive(msg)

    async def conversation(self):
        try:
            await self.live_start(speak=self.spec.speak)
            async for pcm, _ in mic_chunks(rate=24000):
                if self.live is None:
                    break
                self.live.feed_audio(pcm)
        except Exception as exc:
            self.notify("error", {"message": str(exc)})
        finally:
            await self.ws.close()

    async def close(self):
        if self.microphone:
            self.microphone.cancel()
            await asyncio.gather(self.microphone, return_exceptions=True)
        await super().close()


async def run_client(binary, request, cfg, notify):
    binary = Path(binary).resolve(strict=True)
    token = secrets.token_hex(32)
    hub = Hub(cfg, owner_token=token)
    hub.session_factory = partial(DesktopSession, request_spec=request, notify=notify)
    try:
        async with listen(
            hub.websocket,
            "127.0.0.1",
            0,
            max_size=8 << 20,
            origins=[None],
            ping_interval=None,
            logger=ws_logger(),
            close_timeout=1,
        ) as server:
            url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1/session"
            env = dict(os.environ, FREEFALL_OWNER_TOKEN=token, FREEFALL_OWNER_BRAIN=url)
            for vendor in ("ollama", "lmstudio", "vllm", "openai-compatible"):
                env[f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL"] = cfg.base_url_unchecked(vendor)
            if request.demo:
                # The demo always runs the same script. Keep user text out of process listings.
                args = ["--fake", "--brain", url, "--text", "hi"]
            else:
                args = ["--desktop", url, request.mode, request.target]
            process = await asyncio.create_subprocess_exec(
                str(binary),
                *args,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            try:
                out, err = await process.communicate(b"" if request.demo else request.text.encode())
                if process.returncode:
                    raise RuntimeError(err.decode(errors="replace").strip() or "Windows client exited.")
                if b"stopped: Esc pressed twice" in out:
                    raise asyncio.CancelledError
            finally:
                # Closing the socket lets the native client release held input on exit.
                server.close()
                if process.returncode is None:
                    try:
                        async with asyncio.timeout(3):
                            await process.wait()
                    except TimeoutError:
                        process.terminate()
                        await process.wait()
    finally:
        # Each desktop task owns the worker loop and its provider processes.
        # Shut them down before asyncio.run tears that loop down.
        try:
            await chatgpt.close_all()
        finally:
            await aclose_all()
