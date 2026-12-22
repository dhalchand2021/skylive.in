"""Desktop task subprocess: JSON lines in, JSON events out.

The stdin pipe is the lifetime of the desktop connection. EOF or a stop event
cancels the task and lets the shared client's exit stack release held input,
capture, hooks, audio, HTTP clients and the task database.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from typing import TextIO

from . import cli
from .config import split_spec
from .windows_session import WindowsSession
from .redact import redact


class Events:
    def __init__(self, output: TextIO) -> None:
        self.output = output
        self.lock = threading.Lock()

    def emit(self, kind: str, **data) -> None:
        with self.lock:
            self.output.write(json.dumps({"type": kind, **data}, ensure_ascii=False) + "\n")
            self.output.flush()

    def log(self, message: str) -> None:
        self.emit("log", text=redact(str(message)))


def run_arguments(request: dict):
    """Validate the UI request before constructing any live backend."""
    if not isinstance(request, dict) or request.get("type") != "start":
        raise ValueError("expected a start request")
    for name in (
        "text", "provider", "decider", "stt", "live_provider", "speech_voice",
        "tts_voice", "pointer_tolerance", "mode", "capture",
    ):
        if name in request and (not isinstance(request[name], str) or len(request[name]) > 12000):
            raise ValueError(f"invalid {name}")
    for name in ("live", "voice", "drive_consent", "realtime", "speech", "keep_alive", "confirmations"):
        if name in request and not isinstance(request[name], bool):
            raise ValueError(f"invalid {name}")
    if request.get("speech_voice", "system") not in {"system", "openai"}:
        raise ValueError("invalid speech_voice")
    if request.get("pointer_tolerance", "standard") not in {"sensitive", "standard", "assistive"}:
        raise ValueError("invalid pointer_tolerance")
    speech_rate = request.get("speech_rate", 0.5)
    if isinstance(speech_rate, bool) or not isinstance(speech_rate, (int, float)) or not 0 <= speech_rate <= 1:
        raise ValueError("invalid speech_rate")
    display = request.get("display", 1)
    if type(display) is not int or not 0 <= display <= 64:
        raise ValueError("invalid display")
    text = request.get("text", "").strip()
    voice = request.get("voice", False)
    if not text and not voice and not request.get("keep_alive") and not request.get("realtime"):
        raise ValueError("enter a task or choose microphone input")
    mode = request.get("mode", "drive" if request.get("live") else "dry-run")
    if mode not in {"dry-run", "guide", "background", "drive"}:
        raise ValueError("invalid mode")
    if request.get("capture", "screen") not in {"screen", "app"}:
        raise ValueError("invalid capture")
    target = request.get("target")
    if target is not None and (type(target) not in (int, str) or isinstance(target, str) and len(target) > 256):
        raise ValueError("invalid target")
    argv = ["run", "--display", str(display)]
    if voice:
        argv.append("--voice")
    else:
        argv.extend(("--text", text))
    for name in ("provider", "decider", "stt"):
        value = request.get(name, "").strip()
        if value:
            argv.extend(("--" + name, value))
    argv.extend(("--live", "--yes-live") if mode == "drive" else ("--dry-run",))
    args = cli.build_parser().parse_args(argv)
    cfg = cli._config_from_args(args)
    # A frozen desktop may run from Program Files, where CWD isn't writable.
    # Keep run files next to the per-user task database unless explicitly set.
    if cfg.runs_dir == "runs":
        from pathlib import Path

        cfg.runs_dir = str(Path(cfg.data_dir) / "runs")
    if args.live and split_spec(cfg.provider)[0] == "fake":
        raise ValueError("Demo uses scripted actions; choose a real model before enabling live input")
    # Keep task text as the initial turn when the same session also enables PTT.
    args.text = text
    cfg.dry_run = not args.live
    if request.get("live_provider", "").strip():
        cfg.live_provider = request["live_provider"].strip()
    return args, cfg


async def run_request(request: dict, source: TextIO, events: Events) -> int:
    args, cfg = run_arguments(request)
    loop = asyncio.get_running_loop()
    messages: asyncio.Queue = asyncio.Queue()

    def read_messages() -> None:
        try:
            for line in source:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    loop.call_soon_threadsafe(messages.put_nowait, message)
        except (OSError, RuntimeError, ValueError):
            pass
        finally:
            try:
                loop.call_soon_threadsafe(messages.put_nowait, {"type": "disconnect"})
            except RuntimeError:  # the run already finished and the loop closed
                pass

    threading.Thread(target=read_messages, name="desktop-control", daemon=True).start()
    client = WindowsSession(cfg, events)
    reader = None
    try:
        options = dict(request)
        options.setdefault("drive_consent", request.get("live") is True)
        await client.open(options)
        if args.text and args.text.strip():
            await client.handle(dict(type="text", text=args.text))
        if request.get("realtime"):
            await client.handle(dict(type="live.start", provider=request.get("live_provider")))
        elif request.get("voice") and not request.get("keep_alive"):
            await client.handle(dict(type="voice.start"))
        keep_alive = request.get("keep_alive", False) or request.get("realtime", False)
        while True:
            if reader is None:
                reader = asyncio.create_task(messages.get())
            job = client.session.job or client.session.transcription
            waiters = [reader]
            changed = None
            if hasattr(client, "changed"):
                client.changed.clear()
                changed = asyncio.create_task(client.changed.wait())
                waiters.append(changed)
            if not keep_alive and job is not None:
                if job.done():
                    if changed is not None:
                        changed.cancel()
                        await asyncio.gather(changed, return_exceptions=True)
                    await job
                    return 1 if client.session.stopped else 0
                waiters.append(job)
            done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
            if changed is not None and changed not in done:
                changed.cancel()
                await asyncio.gather(changed, return_exceptions=True)
            if reader not in done:
                continue
            message = reader.result()
            reader = None
            kind = message.get("type")
            if kind in ("shutdown", "disconnect"):
                events.log("Stopped; held input and session resources released.")
                return 130 if kind == "disconnect" else 0
            try:
                await client.handle(message)
            except (ValueError, TypeError, OSError, RuntimeError, KeyError) as exc:
                events.log(str(exc))
                events.emit("error", message=redact(str(exc)))
            if kind == "stop" and not keep_alive:
                events.log("Stopped; held input and session resources released.")
                return 130
    finally:
        if reader is not None:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        await client.close()


def main() -> int:
    # GUI-subsystem executables have no default stdio objects. The desktop
    # launches this worker with redirected handles; open those explicitly.
    source = sys.stdin or os.fdopen(0, "r", encoding="utf-8")
    output = sys.stdout or os.fdopen(1, "w", encoding="utf-8", buffering=1)
    events = Events(output)
    try:
        request = json.loads(source.readline())
        status = asyncio.run(run_request(request, source, events))
    except Exception as exc:
        detail = redact(f"{type(exc).__name__}: {exc}")
        events.log(detail)
        events.emit("error", message=detail)
        status = 2
    except KeyboardInterrupt:
        events.log("Stopped by user.")
        status = 130
    events.emit("exit", code=status)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
