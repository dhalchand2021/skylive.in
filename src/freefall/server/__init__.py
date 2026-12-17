"""WebSocket sessions and an owner-only local control channel.

POSIX uses a unix socket in ~/.freefall (0700). Windows has no asyncio unix
server, so there the control channel is a loopback TCP port; its port and a
random per-run token go to ~/.freefall/control-<port>.json, protected by the
user profile's ACLs, and every request must carry that token.
"""

import asyncio
import hmac
import json
import logging
import os
import secrets
import struct
import sys
import tempfile
from pathlib import Path

from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosed, InvalidMessage, InvalidUpgrade

from ..paths import resolve_data_dir
from ..windows_security import ensure_private_directory, ensure_private_file
from .dispatch import DryRunOnly
from .session import Session


def socket_path(port):
    directory = resolve_data_dir()
    if sys.platform == "win32":
        ensure_private_directory(directory)
        return directory / f"control-{port}.json"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.stat()
    if info.st_uid == os.getuid() and info.st_mode & 0o077 and not info.st_mode & 0o022:
        # Made earlier under the default umask: others could read it but never
        # write to it, so nothing can have been planted and tightening is safe.
        directory.chmod(0o700)
        info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("~/.freefall must be private (0700)")
    return directory / f"control-{port}.sock"


class Hub:
    def __init__(self, cfg):
        self.cfg = cfg
        self.sessions = set()

    async def websocket(self, ws):
        if ws.request.path != "/v1/session":
            await ws.close(1008, "expected /v1/session")
            return
        s = Session(self.cfg, ws)
        try:
            raw = await asyncio.wait_for(ws.recv(), 10)
            if not isinstance(raw, str):
                raise ValueError
            first = json.loads(raw)
            if not isinstance(first["data"], dict):
                raise ValueError
            if first["type"] != "session.create":
                raise ValueError
            await s.create(first["data"])
            self.sessions.add(s)
            async for msg in ws:
                try:
                    await s.receive(msg)
                except DryRunOnly as exc:
                    await s.emit("error", code="dry_run_only", message=str(exc))
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    RecursionError,
                    OverflowError,
                    SyntaxError,
                    struct.error,
                    OSError,
                ):
                    await s.emit(
                        "error",
                        code="bad_event",
                        message="Invalid event or busy session",
                    )
        except (ValueError, TypeError, KeyError, IndexError, RecursionError, TimeoutError):
            await ws.close(1008, "invalid session.create or missing consent")
        except ConnectionClosed:
            pass
        finally:
            self.sessions.discard(s)
            await s.close()

    async def control(self, reader, writer, *, token=None):
        try:
            while True:
                raw = await asyncio.wait_for(reader.readline(), 5)
                if not raw:
                    break
                keep_open = False
                try:
                    req = json.loads(raw)
                    if not isinstance(req, dict):
                        raise ValueError("invalid control request")
                    if token is not None:  # Windows loopback port: authenticate every request
                        presented = req.pop("token", None)
                        if not isinstance(presented, str) or not hmac.compare_digest(presented, token):
                            raise ValueError("unauthorized")
                    if req.get("op") == "ping":
                        # Bridge uses this application-level handshake before treating an
                        # endpoint file as a live Freefall session. Keep the connection
                        # open so the caller can send its real MCP request on it.
                        result = {"ok": True, "service": "freefall-control", "version": 1}
                        keep_open = True
                    elif not self.sessions:
                        result = {"offline": True}
                    elif len(self.sessions) > 1:
                        raise ValueError("connect only one app for MCP control")
                    else:
                        result = {"value": await next(iter(self.sessions)).call(**req)}
                except ValueError as exc:
                    result = {"error": str(exc)}
                except Exception:
                    result = {"error": "control request failed"}
                writer.write(json.dumps(result).encode() + b"\n")
                await writer.drain()
                if not keep_open:
                    break
        finally:
            writer.close()


class _WindowsControl:
    """Loopback control server plus its endpoint file, removed on exit."""

    def __init__(self, server, path, lock):
        self.server, self.path, self.lock = server, path, lock

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        try:
            self.path.unlink(missing_ok=True)
        finally:
            try:
                self.server.close()
                await self.server.wait_closed()
            finally:
                self.lock.close()
        return False


class _ControlEndpointLock:
    """Cross-process singleton lock for a control endpoint.

    The lock file is deliberately persistent. Unlinking a locked file can let
    another process create and lock a second inode at the same path.
    """

    def __init__(self, endpoint):
        self.path = endpoint.with_name(endpoint.name + ".lock")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("a+b")
        self._locker = None
        try:
            if os.name == "nt":
                ensure_private_file(self.path)
            self.file.seek(0, os.SEEK_END)
            if self.file.tell() == 0:
                self.file.write(b"\0")
                self.file.flush()
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt

                try:
                    msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise RuntimeError("control endpoint is already in use") from exc
                self._locker = msvcrt
            else:
                import fcntl

                try:
                    fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    raise RuntimeError("control endpoint is already in use") from exc
                self._locker = fcntl
        except BaseException:
            self.file.close()
            raise

    def close(self):
        if self.file.closed:
            return
        try:
            if self._locker is not None:
                if os.name == "nt":
                    self.file.seek(0)
                    self._locker.locking(self.file.fileno(), self._locker.LK_UNLCK, 1)
                else:
                    self._locker.flock(self.file.fileno(), self._locker.LOCK_UN)
        except OSError:
            pass
        finally:
            self.file.close()


async def _start_windows_control(hub, path):
    path = Path(path)
    lock = _ControlEndpointLock(path)
    token = secrets.token_hex(32)
    server = None
    tmp = None
    try:
        server = await asyncio.start_server(
            lambda r, w: hub.control(r, w, token=token), "127.0.0.1", 0, limit=256 << 10
        )
        fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"port": server.sockets[0].getsockname()[1], "token": token}))
        ensure_private_file(tmp)
        os.replace(tmp, path)
    except BaseException:
        try:
            if tmp is not None:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            if server is not None:
                server.close()
                try:
                    await server.wait_closed()
                except BaseException:
                    pass
        finally:
            lock.close()
        raise
    return _WindowsControl(server, path, lock)


class _ProbeFilter(logging.Filter):
    """Drop websockets' "opening handshake failed" traceback when the peer was
    only checking the port: the macOS app connects and closes to see whether a
    brain is listening, and plain HTTP clients send `Connection: close`. Any
    other handshake failure keeps its traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.getMessage() != "opening handshake failed" or not record.exc_info:
            return True
        exc = record.exc_info[1]
        probe = isinstance(exc, InvalidUpgrade) or (
            isinstance(exc, InvalidMessage) and isinstance(exc.__cause__, EOFError)
        )
        return not probe


def ws_logger() -> logging.Logger:
    log = logging.getLogger("freefall.server.ws")
    if not any(isinstance(f, _ProbeFilter) for f in log.filters):
        log.addFilter(_ProbeFilter())
    return log


async def serve(host, port, cfg):
    hub = Hub(cfg)
    path = socket_path(port)
    async with listen(hub.websocket, host, port, max_size=8 << 20, origins=[None], logger=ws_logger()):
        if sys.platform == "win32":
            control = await _start_windows_control(hub, path)
        else:
            control = await asyncio.start_unix_server(hub.control, path)
        async with control:
            await asyncio.Future()
