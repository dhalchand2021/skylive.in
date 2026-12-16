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
    for name in ("text", "provider", "decider", "stt"):
        if name in request and (not isinstance(request[name], str) or len(request[name]) > 12000):
            raise ValueError(f"invalid {name}")
    for name in ("live", "voice"):
        if name in request and not isinstance(request[name], bool):
            raise ValueError(f"invalid {name}")
    display = request.get("display", 1)
    if type(display) is not int or not 0 <= display <= 64:
        raise ValueError("invalid display")
    text = request.get("text", "").strip()
    voice = request.get("voice", False)
    if not text and not voice:
        raise ValueError("enter a task or choose microphone input")
    argv = ["run", "--display", str(display)]
    if voice:
        argv.append("--voice")
    else:
        argv.extend(("--text", text))
    for name in ("provider", "decider", "stt"):
        value = request.get(name, "").strip()
        if value:
            argv.extend(("--" + name, value))
    argv.extend(("--live", "--yes-live") if request.get("live", False) else ("--dry-run",))
    args = cli.build_parser().parse_args(argv)
    cfg = cli._config_from_args(args)
    # A frozen desktop may run from Program Files, where CWD isn't writable.
    # Keep run files next to the per-user task database unless explicitly set.
    if cfg.runs_dir == "runs":
        from pathlib import Path

        cfg.runs_dir = str(Path(cfg.data_dir) / "runs")
    if args.live and split_spec(cfg.provider)[0] == "fake":
        raise ValueError("Demo uses scripted actions; choose a real model before enabling live input")
    cfg.dry_run = not args.live
    return args, cfg


async def run_request(request: dict, source: TextIO, events: Events) -> int:
    args, cfg = run_arguments(request)
    loop = asyncio.get_running_loop()
    messages: asyncio.Queue = asyncio.Queue()
    pending: dict[int, asyncio.Future[bool]] = {}
    serial = 0

    def read_messages() -> None:
        try:
            for line in source:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    loop.call_soon_threadsafe(messages.put_nowait, message)
        except (OSError, ValueError):
            pass
        finally:
            try:
                loop.call_soon_threadsafe(messages.put_nowait, {"type": "stop"})
            except RuntimeError:  # the run already finished and the loop closed
                pass

    async def confirm(cmd, verdict) -> bool:
        nonlocal serial
        from .safety.gate import describe_command

        serial += 1
        identifier = serial
        answer = loop.create_future()
        pending[identifier] = answer
        events.emit("confirm", id=identifier, action=describe_command(cmd), reason=verdict.reason)
        try:
            return await asyncio.wait_for(answer, timeout=60)
        except TimeoutError:
            return False
        finally:
            pending.pop(identifier, None)

    threading.Thread(target=read_messages, name="desktop-control", daemon=True).start()
    task = asyncio.create_task(cli._run_async(args, cfg, printer=events.log, confirm=confirm))
    reader = None
    try:
        while not task.done():
            reader = asyncio.create_task(messages.get())
            done, _ = await asyncio.wait((reader, task), return_when=asyncio.FIRST_COMPLETED)
            if task in done:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
                break
            message = reader.result()
            if message.get("type") == "stop":
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                events.log("Stopped; held input and session resources released.")
                return 130
            if message.get("type") == "confirm":
                future = pending.get(message.get("id"))
                if future is not None and not future.done():
                    future.set_result(message.get("approved") is True)
        return await task
    finally:
        if reader is not None:
            reader.cancel()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def main() -> int:
    # GUI-subsystem executables have no default stdio objects. The desktop
    # launches this worker with redirected handles; open those explicitly.
    source = sys.stdin or os.fdopen(0, "r", encoding="utf-8")
    output = sys.stdout or os.fdopen(1, "w", encoding="utf-8", buffering=1)
    events = Events(output)
    try:
        request = json.loads(source.readline())
        status = asyncio.run(run_request(request, source, events))
    except (ValueError, OSError, RuntimeError) as exc:
        events.log(f"{type(exc).__name__}: {exc}")
        status = 2
    except KeyboardInterrupt:
        events.log("Stopped by user.")
        status = 130
    events.emit("exit", code=status)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
