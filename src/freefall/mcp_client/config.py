"""External MCP server config: a `[[mcp_servers]]` list of tables."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]|_(?!_))*$")  # no "__": it separates server and tool


@dataclass(frozen=True)
class ServerConfig:
    name: str
    transport: str  # "stdio" | "streamable-http"
    command: str = ""
    args: tuple[str, ...] = ()
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    allow_remote: bool = False


def _strs(value, what, name):
    if not isinstance(value, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        raise ValueError(f"mcp server {name!r}: {what} must be a table of strings")
    return dict(value)


def _one(raw) -> ServerConfig:
    if not isinstance(raw, dict):
        raise ValueError("each mcp server must be a table")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME.match(name):
        raise ValueError(f"mcp server name {name!r} must be letters, digits, '-' or single '_'")
    transport = raw.get("transport")
    if transport == "stdio":
        command, args = raw.get("command"), raw.get("args", [])
        if not isinstance(command, str) or not command.strip():
            raise ValueError(f"mcp server {name!r}: empty command")
        if not isinstance(args, (list, tuple)) or not all(isinstance(a, str) for a in args):
            raise ValueError(f"mcp server {name!r}: args must be a list of strings")
        return ServerConfig(
            name, "stdio", command=command, args=tuple(args), env=_strs(raw.get("env", {}), "env", name)
        )
    if transport == "streamable-http":
        url = raw.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValueError(f"mcp server {name!r}: empty url")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError(f"mcp server {name!r}: url must be http(s)")
        allow = raw.get("allow_remote", False)
        if allow is not True and allow is not False:
            raise ValueError(f"mcp server {name!r}: allow_remote must be true or false")
        if parts.hostname not in LOOPBACK and not allow:
            raise ValueError(f"mcp server {name!r}: non-loopback url needs allow_remote = true")
        return ServerConfig(
            name, "streamable-http", url=url, headers=_strs(raw.get("headers", {}), "headers", name), allow_remote=allow
        )
    raise ValueError(f"mcp server {name!r}: unknown transport {transport!r}")


def load_servers(cfg) -> list[ServerConfig]:
    """`cfg` is a config dict (with `mcp_servers`), a list of server dicts, or a TOML file path."""
    if isinstance(cfg, (str, Path)):
        cfg = tomllib.loads(Path(cfg).read_text(encoding="utf-8"))
    rows = cfg.get("mcp_servers", []) if isinstance(cfg, dict) else cfg
    if not isinstance(rows, (list, tuple)):
        raise ValueError("mcp_servers must be a list of tables")
    servers = [_one(r) for r in rows]
    if len({s.name for s in servers}) != len(servers):
        raise ValueError("duplicate mcp server name")
    return servers
