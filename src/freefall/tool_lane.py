"""Tool lane: the planner's `call SERVER.TOOL {json}` lines, sent to MCP servers.

Off unless the user config lists servers (`[mcp_servers.NAME]`, config.py).
Each server names the tools the planner may use (`enabled_tools`); nothing
else on the server is offered or callable. Freefall is the MCP client here;
`freefall mcp` (mcp/__init__.py), where it is the server, is unrelated.

What the lane does, and what it leaves to the brain and the safety gate:
- `ready()` connects to each server once, lists its tools and keeps the
  allowed ones with their annotations. A server that fails offers nothing.
- `Tool.read_only`: the user listed the tool in `read_only_tools` and the
  server marks it `readOnlyHint`. Only such a tool runs without asking
  (safety/gate.py). The annotation is the server's own claim, so it can
  only take the user's "don't ask" away, never grant it.
- `call()` opens a connection for one call and closes it. A stdio server is
  a fresh process with only HOME, PATH and the variables named in
  `env_vars`: no provider key reaches it. A bearer token is read from the
  environment variable named in `bearer_token_env_var` at call time.
- `wrap()` fences a result as untrusted text for the next planner turn,
  capped at MAX_RESULT_CHARS, under an id the text cannot guess.

A call sends its arguments off this computer. The planner sees the screen
(private data, and text anyone can put there), so every argument can carry
either. `labels()` is the seam for screen redaction: a `[EMAIL_1]` label in
the arguments always asks.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from .redact import error_text, redact, remember_env

CONNECT_TIMEOUT_S = 10.0
CALL_TIMEOUT_S = 30.0
MAX_RESULT_CHARS = 4000  # of one result, in the next turn's context
MAX_ERROR_CHARS = 500
MAX_DESCRIPTION_CHARS = 160
MAX_SCHEMA_CHARS = 300
MAX_TOOLS_PER_SERVER = 20
# A redaction label: stands for a value the model never saw.
LABEL = re.compile(r"\[[A-Z][A-Z_]{1,20}_\d{1,4}\]")


@dataclass(frozen=True)
class Tool:
    server: str
    name: str
    description: str  # the server's text, one line, cut
    schema: str  # compact input schema for the prompt
    read_only: bool  # on the user's read_only_tools list, and readOnlyHint is true
    asks_because: str  # shown in the confirmation when not read_only

    @property
    def line(self) -> str:
        """One prompt line: how to call it, whether it asks, what it is for."""
        kind = "read-only" if self.read_only else "asks the user first"
        return f"call {self.server}.{self.name} {self.schema}   ({kind}) {self.description}".rstrip()


def _one_line(text: object, limit: int) -> str:
    s = " ".join(str(text or "").split())
    s = "".join(ch if ch.isprintable() else " " for ch in s)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def compact_schema(schema: object) -> str:
    """{"base": string, "date?": string}: argument names and JSON types, `?` when optional."""
    if not isinstance(schema, dict) or not isinstance(schema.get("properties"), dict):
        return "{}"
    required = set(schema.get("required") or [])
    parts = []
    for key, spec in schema["properties"].items():
        spec = spec if isinstance(spec, dict) else {}
        kind = "|".join(json.dumps(v) for v in spec["enum"][:6]) if isinstance(spec.get("enum"), list) else None
        kind = kind or (spec.get("type") if isinstance(spec.get("type"), str) else "any")
        parts.append(f'"{_one_line(key, 40)}{"" if key in required else "?"}": {_one_line(kind, 60)}')
    return _one_line("{" + ", ".join(parts) + "}", MAX_SCHEMA_CHARS)


def _tool(server: str, t: Any, marked: bool) -> Tool:
    """`marked`: the user listed the tool in `read_only_tools`. It runs
    without asking only when the server says the same (`readOnlyHint`)."""
    a = getattr(t, "annotations", None)
    hinted = getattr(a, "readOnlyHint", None) is True
    if not marked:
        why = "not on your read_only_tools list"
        if not hinted and getattr(a, "destructiveHint", None) is not False:
            why += ", may be destructive"  # the MCP default for destructiveHint is true
    else:
        why = "you listed it as read-only, its server does not"
    return Tool(
        server,
        t.name,
        _one_line(t.description, MAX_DESCRIPTION_CHARS),
        compact_schema(t.inputSchema),
        marked and hinted,
        why,
    )


def labels(arguments: object) -> list[str]:
    """Redaction labels anywhere in the arguments (keys and values), in order."""
    return LABEL.findall(json.dumps(arguments, ensure_ascii=False))


def wrap(name: str, text: str, error: bool = False) -> str:
    """A tool result (or error) as a fenced, capped, untrusted block. The
    fence id is random per result and `<<<` / `>>>` are taken out of the text,
    so the text can neither close its block nor open another."""
    limit = MAX_ERROR_CHARS if error else MAX_RESULT_CHARS
    more = len(text) - limit
    body = text[:limit].replace("<<<", "< < <").replace(">>>", "> > >")
    if more > 0:
        body += f"\n[cut: {more} more characters]"
    fence = secrets.token_hex(4)
    kind = "error from" if error else "result of"
    return f"<<<tool_output {fence}> {kind} {name}\n{body}\ntool_output {fence}>>>"


def result_text(result: Any) -> str:
    """The text of an MCP CallToolResult; other content is named, not sent on."""
    parts = []
    for item in getattr(result, "content", None) or []:
        text = getattr(item, "text", None)
        parts.append(text if isinstance(text, str) else f"[{getattr(item, 'type', 'content')} left out]")
    if not parts and getattr(result, "structuredContent", None) is not None:
        parts.append(json.dumps(result.structuredContent, ensure_ascii=False))
    return "\n".join(parts) or "(empty result)"


class ToolLane:
    def __init__(self, servers: dict[str, dict[str, Any]]):
        self.servers = servers
        self.tools: dict[tuple[str, str], Tool] | None = None  # None: not listed yet
        self.errors: list[str] = []  # servers that offered nothing, and why (no secrets)
        self._lock = asyncio.Lock()
        for spec in servers.values():
            for env in [spec.get("bearer_token_env_var"), *spec.get("env_vars", [])]:
                if env:
                    remember_env(env)  # its value is scrubbed from errors

    def headers(self, server: str) -> dict[str, str]:
        env = self.servers[server].get("bearer_token_env_var")
        if not env:
            return {}
        token = os.environ.get(env)
        if not token:
            raise ValueError(f"{env} is not set")
        return {"Authorization": f"Bearer {token}"}

    def environment(self, server: str) -> dict[str, str]:
        from mcp.client.stdio import get_default_environment

        named = self.servers[server].get("env_vars", [])
        return get_default_environment() | {k: os.environ[k] for k in named if k in os.environ}

    @asynccontextmanager
    async def _session(self, server: str):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.client.streamable_http import streamablehttp_client

        spec = self.servers[server]
        if "url" in spec:
            transport = streamablehttp_client(spec["url"], headers=self.headers(server))
        else:
            params = StdioServerParameters(
                command=spec["command"], args=list(spec.get("args", [])), env=self.environment(server)
            )
            transport = stdio_client(params)
        async with transport as streams, ClientSession(streams[0], streams[1]) as session:
            await session.initialize()
            yield session

    async def _list(self, server: str) -> list[Tool]:
        allowed = set(self.servers[server]["enabled_tools"])
        marked = set(self.servers[server].get("read_only_tools", []))
        found, cursor = [], None
        async with asyncio.timeout(CONNECT_TIMEOUT_S):
            async with self._session(server) as session:
                for _ in range(10):  # pages
                    page = await session.list_tools(cursor)
                    found += [_tool(server, t, t.name in marked) for t in page.tools if t.name in allowed]
                    cursor = page.nextCursor
                    if not cursor:
                        break
        return found[:MAX_TOOLS_PER_SERVER]

    async def ready(self) -> list[str]:
        """List every server's allowed tools, once. Never raises: a server
        that cannot be reached offers nothing and is named in `errors`,
        which the call that did the listing returns (to report them once)."""
        async with self._lock:
            if self.tools is not None:
                return []
            tools: dict[tuple[str, str], Tool] = {}
            listed = await asyncio.gather(*(self._list(s) for s in self.servers), return_exceptions=True)
            for server, found in zip(self.servers, listed):
                if isinstance(found, asyncio.CancelledError):
                    raise found
                if isinstance(found, BaseException):
                    self.errors.append(f"tool server {server!r} is not available: {_failure(found)}")
                    continue
                for t in found:
                    tools[(server, t.name)] = t
            self.tools = tools
            return self.errors

    def get(self, server: str, tool: str) -> Tool | None:
        return (self.tools or {}).get((server, tool))

    def lines(self) -> list[str]:
        return [t.line for t in (self.tools or {}).values()]

    async def call(self, tool: Tool, arguments: dict[str, Any]) -> tuple[str, bool]:
        """Run one call. Returns (text, failed); a failure is text for the
        planner (the server's error, a timeout, a server that is gone)."""
        try:
            async with asyncio.timeout(CALL_TIMEOUT_S):
                async with self._session(tool.server) as session:
                    result = await session.call_tool(tool.name, arguments)
            # A server can echo the token it was sent ("invalid key sk-..."): never on to the model or the log.
            return redact(result_text(result)), bool(result.isError)
        except Exception as exc:
            return f"the call did not complete: {_failure(exc)}", True


def _failure(exc: BaseException) -> str:
    if isinstance(exc, TimeoutError):
        return "timed out"
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:  # anyio task groups
        exc = exc.exceptions[0]
    return error_text(exc, limit=MAX_ERROR_CHARS) or type(exc).__name__


def tool_lane(cfg) -> ToolLane | None:
    """The lane for this config, or None when no server is listed (the default)."""
    servers = getattr(cfg, "mcp_servers", None)
    return ToolLane(servers) if servers else None
