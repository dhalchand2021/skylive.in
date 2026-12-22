"""Client bridge to external MCP servers. Their tools are untrusted: every call is
risk-assessed (`ExternalToolPolicy`), confirmed by the caller when needed, and results are
sanitised before the model sees them."""

from __future__ import annotations

import asyncio
import re
from contextlib import AsyncExitStack

from ..types import ToolSpec
from .config import ServerConfig, load_servers
from .policy import ExternalToolPolicy

__all__ = [
    "ServerConfig",
    "load_servers",
    "ExternalToolPolicy",
    "McpClientPool",
    "ExternalToolDenied",
    "ExternalToolError",
    "sanitize",
]

MAX_RESULT_CHARS = 8000
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


class ExternalToolDenied(PermissionError):
    """Policy denied the call, or the confirm hook refused it."""


class ExternalToolError(RuntimeError):
    """The external server reported an error, timed out or is unreachable."""


def sanitize(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    text = _CONTROL.sub("", str(text)).replace("\r\n", "\n").replace("\r", "\n")
    return text if len(text) <= limit else text[:limit] + f"\n[truncated {len(text) - limit} chars]"


def split_name(name: str):
    if not name.startswith("mcp__") or "__" not in name[5:]:
        raise ExternalToolDenied(f"not an external tool name: {name!r}")
    server, tool = name[5:].split("__", 1)
    return server, tool


class _ServerConn:
    """Owns one MCP connection inside a single asyncio task (setup and cleanup share that task)."""

    def __init__(self, cfg: ServerConfig, connect_timeout: float):
        self.cfg = cfg
        self.connect_timeout = connect_timeout
        self.session: object | None = None
        self.error: BaseException | None = None
        self._ready = asyncio.Event()
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name=f"mcp-client-{self.cfg.name}")

    async def wait_ready(self):
        self.start()
        try:
            await asyncio.wait_for(self._ready.wait(), self.connect_timeout)
        except BaseException:
            await self.close()
            raise
        if self.error is not None:
            err = self.error
            await self.close()
            raise err
        return self.session

    async def close(self) -> None:
        self._stop.set()
        task = self._task
        if task is None:
            return
        if not self._ready.is_set() and not task.done():
            task.cancel()
        if not task.done():
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - owner task already cleaned up
                pass
        else:
            try:
                task.result()
            except (asyncio.CancelledError, Exception):  # noqa: BLE001 - surface already handled in wait_ready
                pass

    async def _run(self) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import get_default_environment, stdio_client
        from mcp.client.streamable_http import streamablehttp_client

        try:
            async with AsyncExitStack() as stack:
                if self.cfg.transport == "stdio":
                    # Minimal allow-list env (never the parent's secrets) plus what the config declares.
                    params = StdioServerParameters(
                        command=self.cfg.command,
                        args=list(self.cfg.args),
                        env={**get_default_environment(), **self.cfg.env},
                    )
                    read, write = await stack.enter_async_context(stdio_client(params))
                else:
                    read, write, _ = await stack.enter_async_context(
                        streamablehttp_client(self.cfg.url, headers=self.cfg.headers or None)
                    )
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
                self.session = session
                self._ready.set()
                await self._stop.wait()
        except asyncio.CancelledError:
            pass
        except BaseException as exc:  # noqa: BLE001 - delivered to wait_ready()
            self.error = exc
        finally:
            self.session = None
            self._ready.set()


class McpClientPool:
    def __init__(self, servers, *, policy=None, call_timeout=60.0, connect_timeout=20.0):
        self.servers = {s.name: s for s in servers}
        self.policy = policy or ExternalToolPolicy()
        self.call_timeout = call_timeout
        self.connect_timeout = connect_timeout
        self.errors: dict[str, str] = {}  # server -> why it could not connect (no secrets)
        self._conns: dict[str, _ServerConn] = {}
        self._tools: dict[str, tuple[str, object]] = {}  # namespaced -> (server, mcp Tool)
        self._lock = asyncio.Lock()

    async def _connect(self, name):
        async with self._lock:
            conn = self._conns.get(name)
            if conn is not None and conn.session is not None:
                return conn.session
            conn = _ServerConn(self.servers[name], self.connect_timeout)
            self._conns[name] = conn
            try:
                return await conn.wait_ready()
            except asyncio.CancelledError:
                self._conns.pop(name, None)
                raise
            except Exception as exc:  # noqa: BLE001 - one bad server must not break the rest
                self._conns.pop(name, None)
                self.errors[name] = type(exc).__name__
                raise ExternalToolError(f"mcp server {name!r} unavailable ({type(exc).__name__})") from None

    async def list_tools(self):
        """Connect lazily and return [(namespaced_name, mcp Tool)]; unreachable servers are skipped."""
        for name in self.servers:
            if any(s == name for s, _ in self._tools.values()):
                continue
            try:
                session = await self._connect(name)
                result = await asyncio.wait_for(session.list_tools(), self.connect_timeout)
            except Exception as exc:  # noqa: BLE001
                self.errors.setdefault(name, type(exc).__name__)
                continue
            for tool in result.tools:
                self._tools[f"mcp__{name}__{tool.name}"] = (name, tool)
        return [(n, t) for n, (_, t) in self._tools.items()]

    async def tool_specs(self) -> list[ToolSpec]:
        await self.list_tools()
        return [
            ToolSpec(n, sanitize(f"[external: {srv}] {t.description or ''}", 1000), dict(t.inputSchema or {}))
            for n, (srv, t) in self._tools.items()
        ]

    async def call(self, name, args, confirm=None) -> str:
        """Run one external tool. `confirm(tool_name, args, risk_hint)` is awaited (bool) whenever the
        policy says confirm; with no hook, such calls are refused. Returns sanitised text."""
        args = args or {}
        await self.list_tools()
        server, tool = self._tools.get(name) or (None, None)
        if tool is None:
            raise ExternalToolDenied(f"unknown external tool {name!r}")
        verdict = self.policy.assess(name, args, tool.description or "")
        if verdict.action == "deny":
            raise ExternalToolDenied(verdict.reason)
        if verdict.action == "confirm":
            ok = confirm is not None and await confirm(name, args, verdict.reason)
            if ok is not True:
                raise ExternalToolDenied(f"not confirmed: {verdict.reason}")
        session = await self._connect(server)
        try:
            result = await asyncio.wait_for(session.call_tool(tool.name, args), self.call_timeout)
        except TimeoutError:
            raise ExternalToolError(f"{name} timed out after {self.call_timeout:g}s") from None
        except Exception as exc:  # noqa: BLE001
            raise ExternalToolError(f"{name} failed ({type(exc).__name__})") from None
        text = "\n".join(
            c.text if getattr(c, "type", "") == "text" else f"[{getattr(c, 'type', 'content')} omitted]"
            for c in result.content
        )
        if result.isError:
            raise ExternalToolError(sanitize(text) or f"{name} reported an error")
        return sanitize(text)

    async def close(self):
        conns = list(self._conns.values())
        self._conns.clear()
        self._tools.clear()
        for conn in conns:
            await conn.close()
