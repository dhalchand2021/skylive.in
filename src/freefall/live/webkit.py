"""WebKit call transport for ChatGPT Live: a hidden WKWebView helper.

The brain speaks JSON lines to the freefall-call-helper process (see
app/Sources/FreefallCallHelper/main.swift). The WebView owns the microphone,
the speaker and the oai-events data channel. That keeps the PCM audio path
of the other backends out of this transport. send_audio is a no-op here and
incoming yields data channel events only.

Set FREEFALL_CALL_HELPER to use a helper binary outside the default build
locations. Set FREEFALL_CALL_HELPER_SILENT=1 for smoke tests. A silent
offer uses a generated silent track instead of the microphone, so a
connection test needs no microphone permission and no speech.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, AsyncIterator

from ..providers.base import ProviderError


def helper_path(explicit: str | Path | None = None) -> Path:
    if explicit is not None:
        cand = Path(explicit)
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
        raise ProviderError(f"ChatGPT Live helper not found at {cand}")
    candidates: list[Path] = []
    env = os.environ.get("FREEFALL_CALL_HELPER")
    if env:
        candidates.append(Path(env))
    root = Path(__file__).resolve().parents[3]
    candidates.append(root / "app" / "build" / "Freefall.app" / "Contents" / "Helpers" / "freefall-call-helper")
    candidates.append(root / "app" / ".build" / "debug" / "freefall-call-helper")
    candidates.append(root / "app" / ".build" / "release" / "freefall-call-helper")
    candidates.append(Path("/Applications/Freefall.app/Contents/Helpers/freefall-call-helper"))
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return cand
    raise ProviderError(
        "ChatGPT Live found no freefall-call-helper. Build it with "
        "swift build --product freefall-call-helper in the app folder, "
        "or set FREEFALL_CALL_HELPER"
    )


class WebKitCallTransport:
    """One call through the helper process. Spawns lazily on offer."""

    out_rate = 24_000  # unused (no PCM path), kept for the protocol shape
    # The WebView captures the microphone and plays the reply itself, so the
    # agent must not also pump client microphone PCM into this transport.
    owns_client_audio = True

    def __init__(self, helper: str | Path | None = None, *, silent: bool | None = None):
        self._explicit = helper
        self._silent = silent
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task | None = None
        self._ready = asyncio.Event()
        self._events: asyncio.Queue[dict | None] = asyncio.Queue()
        self._pending_offer: asyncio.Future[str] | None = None
        self._closed = False

    async def _send(self, obj: dict) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise ProviderError("ChatGPT Live helper is not running")
        proc.stdin.write((json.dumps(obj) + "\n").encode())
        await proc.stdin.drain()

    def _fail_pending_offer(self, text: str) -> None:
        fut = self._pending_offer
        if fut is not None and not fut.done():
            fut.set_exception(ProviderError(f"ChatGPT Live helper: {text}"))

    async def _pump(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            while True:
                raw = await self._proc.stdout.readline()
                if not raw:
                    break
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                kind = msg.get("type")
                if kind == "ready":
                    self._ready.set()
                elif kind == "offer":
                    if self._pending_offer is not None and not self._pending_offer.done():
                        self._pending_offer.set_result(str(msg.get("sdp") or ""))
                elif kind == "event":
                    ev = msg.get("event")
                    if isinstance(ev, dict):
                        await self._events.put(ev)
                elif kind == "error":
                    text = str(msg.get("message") or "helper error")
                    if self._pending_offer is not None and not self._pending_offer.done():
                        self._pending_offer.set_exception(ProviderError(f"ChatGPT Live helper: {text}"))
                    elif not self._ready.is_set():
                        self._ready.set()
                        await self._events.put({"type": "error", "error": {"message": text}})
                    else:
                        await self._events.put({"type": "error", "error": {"message": text}})
        except Exception:
            pass
        # EOF (the helper exited, silently or not) must fail a pending offer
        # at once: nothing more can arrive on its stdout, so waiting for the
        # offer timeout would only hang the connect for a minute.
        self._fail_pending_offer("stopped before sending an SDP offer")
        self._ready.set()
        await self._events.put(None)

    async def _start(self) -> None:
        if self._proc is not None:
            return
        path = helper_path(self._explicit)
        # A .py helper (the test fake on Windows) runs through the interpreter.
        argv = [sys.executable, str(path)] if path.suffix == ".py" else [str(path)]
        self._proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        self._reader = asyncio.create_task(self._pump())
        try:
            async with asyncio.timeout(15):
                await self._ready.wait()
        except TimeoutError as exc:
            raise ProviderError("ChatGPT Live helper did not become ready in 15 s") from exc
        if self._proc.returncode is not None:
            raise ProviderError("the call helper stopped before it was ready")

    async def offer(self) -> str:
        await self._start()
        silent = self._silent
        if silent is None:
            silent = os.environ.get("FREEFALL_CALL_HELPER_SILENT") == "1"
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._pending_offer = fut
        await self._send({"cmd": "offer", "silent": silent})
        try:
            async with asyncio.timeout(60):
                return await fut
        except TimeoutError as exc:
            raise ProviderError("the call helper sent no SDP offer in 60 s") from exc
        finally:
            if self._pending_offer is fut:
                self._pending_offer = None

    async def answer(self, sdp: str) -> None:
        await self._send({"cmd": "answer", "sdp": sdp})

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        # The WebView captures the microphone itself. Nothing to forward.
        return None

    async def send_event(self, event: dict) -> None:
        await self._send({"cmd": "event", "event": event})

    async def incoming(self) -> AsyncIterator[tuple[str, Any]]:
        while True:
            ev = await self._events.get()
            if ev is None:
                return
            yield ("event", ev)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write(b'{"cmd":"close"}\n')
                    await proc.stdin.drain()
            except Exception:
                pass
            try:
                async with asyncio.timeout(2):
                    await proc.wait()
            except TimeoutError:
                proc.kill()
        self._fail_pending_offer("closed before sending an SDP offer")
        if self._reader is not None:
            self._reader.cancel()


def webkit_transport() -> WebKitCallTransport | None:
    if sys.platform != "darwin":
        return None
    return WebKitCallTransport()
