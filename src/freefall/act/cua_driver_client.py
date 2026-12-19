"""Local stdio MCP JSON-RPC 2.0 client for `cua-driver mcp`.

Zero vendor SDK dependencies: speaks the standard newline-delimited JSON-RPC 2.0
MCP stdio protocol (`initialize`, `notifications/initialized`, `tools/call`)
directly to a locally spawned `cua-driver mcp` child process or an injected fake
transport in offline tests.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
from pathlib import Path
from typing import Any, Protocol

MCP_PROTOCOL_VERSION = "2024-11-05"
DEFAULT_TIMEOUT_S = 15.0
SHUTDOWN_WAIT_S = 2.0


class CuaDriverError(RuntimeError):
    """Any transport, protocol or tool-level error reported by `cua-driver`."""


class CuaDriverTimeoutError(CuaDriverError, TimeoutError):
    """Raised when `cua-driver` does not answer a request within its timeout."""


class JsonRpcTransport(Protocol):
    """Minimal line-oriented JSON-RPC transport so tests can stay 100% offline."""

    def send(self, payload: dict[str, Any]) -> None: ...

    def recv(self, timeout_s: float) -> dict[str, Any]: ...

    def close(self) -> None: ...


class StdioSubprocessTransport:
    """Spawn `cua-driver mcp` over local stdio pipes and tear down only that child."""

    def __init__(self, command: list[str], *, env: dict[str, str] | None = None) -> None:
        self.command = list(command)
        try:
            self._proc = subprocess.Popen(
                self.command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
                env=env,
            )
        except OSError as exc:
            raise CuaDriverError(f"could not start cua-driver ({self.command[0]}): {exc}") from exc

        self._lines: queue.Queue[str | None] = queue.Queue()
        self._stderr_tail: list[str] = []
        self._closed = False
        self._stdout_thread = threading.Thread(target=self._read_stdout, name="cua-driver-stdout", daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, name="cua-driver-stderr", daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _read_stdout(self) -> None:
        stream = self._proc.stdout
        if stream is None:
            self._lines.put(None)
            return
        try:
            for line in stream:
                self._lines.put(line)
        except (OSError, ValueError):
            pass
        finally:
            self._lines.put(None)

    def _read_stderr(self) -> None:
        stream = self._proc.stderr
        if stream is None:
            return
        try:
            for line in stream:
                text = line.strip()
                if text:
                    self._stderr_tail.append(text)
                    if len(self._stderr_tail) > 8:
                        del self._stderr_tail[:-8]
        except (OSError, ValueError):
            pass

    def _stderr_summary(self) -> str:
        return "; ".join(self._stderr_tail[-3:])

    def send(self, payload: dict[str, Any]) -> None:
        if self._closed or self._proc.stdin is None:
            raise CuaDriverError("cua-driver transport is closed")
        line = json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n"
        try:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as exc:
            detail = self._stderr_summary()
            suffix = f" ({detail})" if detail else ""
            raise CuaDriverError(f"cua-driver stdin closed: {exc}{suffix}") from exc

    def recv(self, timeout_s: float) -> dict[str, Any]:
        if self._closed:
            raise CuaDriverError("cua-driver transport is closed")
        while True:
            try:
                line = self._lines.get(timeout=timeout_s)
            except queue.Empty as exc:
                raise CuaDriverTimeoutError(f"cua-driver did not reply within {timeout_s:g} s") from exc
            if line is None:
                rc = self._proc.poll()
                detail = self._stderr_summary()
                suffix = f" ({detail})" if detail else ""
                raise CuaDriverError(f"cua-driver exited unexpectedly (code={rc}){suffix}")
            stripped = line.strip()
            if not stripped:
                continue
            try:
                msg = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise CuaDriverError(f"invalid JSON from cua-driver: {exc}") from exc
            if not isinstance(msg, dict):
                raise CuaDriverError("cua-driver returned a non-object JSON-RPC message")
            return msg

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._proc.stdin is not None:
                self._proc.stdin.close()
        except OSError:
            pass
        if self._proc.poll() is None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=SHUTDOWN_WAIT_S)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                try:
                    self._proc.wait(timeout=SHUTDOWN_WAIT_S)
                except subprocess.TimeoutExpired:
                    pass
            except OSError:
                pass
        for stream in (self._proc.stdout, self._proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass


def _extract_tool_error(result: dict[str, Any]) -> str:
    content = result.get("content")
    if isinstance(content, list):
        parts = [
            str(item.get("text", "")).strip()
            for item in content
            if isinstance(item, dict) and item.get("type") == "text" and item.get("text")
        ]
        if parts:
            return " ".join(parts)
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and structured:
        return json.dumps(structured)
    return "tool reported an error"


class CuaDriverClient:
    """Thread-safe MCP stdio client for `cua-driver`.

    Starts lazily on first call, performs the MCP `initialize` handshake once,
    and serializes requests so capture and execution can share one process.
    """

    def __init__(
        self,
        *,
        binary_path: str | Path | None = None,
        extra_args: tuple[str, ...] = (),
        transport: JsonRpcTransport | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        session_label: str = "freefall",
        disable_cursor_overlay: bool = True,
    ) -> None:
        self._binary_path = Path(binary_path) if binary_path is not None else None
        self._extra_args = tuple(extra_args)
        self._transport: JsonRpcTransport | None = transport
        self._timeout_s = timeout_s
        self.session_label = session_label
        self.disable_cursor_overlay = disable_cursor_overlay
        self._lock = threading.RLock()
        self._next_id = 0
        self._initialized = False
        self._closed = False

    def _spawn_command(self) -> list[str]:
        if self._binary_path is None:
            raise CuaDriverError("cua-driver binary path is not configured")
        cmd = [str(self._binary_path), "mcp"]
        if self.disable_cursor_overlay and "--no-overlay" not in self._extra_args:
            cmd.append("--no-overlay")
        cmd.extend(self._extra_args)
        return cmd

    def _ensure_started(self) -> JsonRpcTransport:
        if self._closed:
            raise CuaDriverError("cua-driver client is closed")
        if self._transport is None:
            self._transport = StdioSubprocessTransport(self._spawn_command())
        if not self._initialized:
            self._handshake(self._transport)
            self._initialized = True
        return self._transport

    def _handshake(self, transport: JsonRpcTransport) -> None:
        self._rpc(
            transport,
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "freefall", "version": "0.3.0"},
            },
            timeout_s=self._timeout_s,
        )
        transport.send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        if self.disable_cursor_overlay and self.session_label:
            # When `cua-driver mcp` proxies through an already-running daemon,
            # `--no-overlay` on the proxy does not affect the daemon, so hide
            # Freefall's session cursor explicitly before the first action.
            # Direct mode has no overlay facility and reports isError/method-error,
            # which is safe to ignore here.
            try:
                self._rpc(
                    transport,
                    "tools/call",
                    {
                        "name": "set_agent_cursor_enabled",
                        "arguments": {"session": self.session_label, "enabled": False},
                    },
                    timeout_s=self._timeout_s,
                )
            except CuaDriverTimeoutError:
                self._reset_transport()
                raise
            except CuaDriverError:
                pass

    def _rpc(
        self,
        transport: JsonRpcTransport,
        method: str,
        params: dict[str, Any],
        *,
        timeout_s: float,
    ) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        transport.send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        while True:
            msg = transport.recv(timeout_s)
            # Skip server-initiated JSON-RPC notifications (no "id").
            if "id" not in msg:
                continue
            if msg.get("id") != req_id:
                continue
            if "error" in msg and msg["error"] is not None:
                err = msg["error"]
                if isinstance(err, dict):
                    code = err.get("code")
                    text = err.get("message") or str(err)
                    raise CuaDriverError(f"cua-driver RPC error ({code}): {text}")
                raise CuaDriverError(f"cua-driver RPC error: {err}")
            result = msg.get("result")
            if not isinstance(result, dict):
                raise CuaDriverError(f"cua-driver {method} returned invalid result")
            return result

    def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """Call one MCP tool and return its raw `CallToolResult` dict."""
        args = dict(arguments or {})
        if self.session_label and "session" not in args:
            args["session"] = self.session_label
        with self._lock:
            transport = self._ensure_started()
            try:
                result = self._rpc(
                    transport,
                    "tools/call",
                    {"name": name, "arguments": args},
                    timeout_s=self._timeout_s if timeout_s is None else timeout_s,
                )
            except CuaDriverTimeoutError:
                # A timed-out stdio request can leave an unread reply on the pipe,
                # so tear down the transport instead of desynchronizing later calls.
                self._reset_transport()
                raise
            if result.get("isError"):
                raise CuaDriverError(f"cua-driver {name}: {_extract_tool_error(result)}")
            return result

    def _reset_transport(self) -> None:
        transport, self._transport = self._transport, None
        self._initialized = False
        if transport is not None:
            try:
                transport.close()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._reset_transport()
