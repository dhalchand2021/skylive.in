"""Offline tests for the opt-in Cua Driver execution and capture backend.

No network access, no real OS input injection, and no real screen capture:
downloads use `httpx.MockTransport`, JSON-RPC calls use an in-memory transport
or a tiny local Python stdio stub, and frames are synthetic Pillow images.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import stat
import sys
import tarfile
import textwrap
import zipfile
from typing import Any

import httpx
import pytest
from PIL import Image

from freefall import cli
from freefall.act import backend as act_backend
from freefall.act.cua_driver import (
    CuaDriverBackend,
    CuaDriverTarget,
    parse_window_spec,
    resolve_window_target,
)
from freefall.act.cua_driver_client import (
    CuaDriverClient,
    CuaDriverError,
    CuaDriverTimeoutError,
    StdioSubprocessTransport,
)
from freefall.act.cua_driver_install import (
    CUA_DRIVER_PATH_ENV,
    CUA_DRIVER_VERSION,
    CuaDriverInstallError,
    CuaDriverRelease,
    install_pinned_release,
    release_for_host,
    resolve_binary,
)
from freefall.act.events import OSEvent
from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.capture import backends as capture_backends
from freefall.clock import SessionClock
from freefall.commands import parse_line
from freefall.config import ConfigError, load_config
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.types import DisplayGeometry, Frame


# ------------------------------------------------------------------ helpers
class FakeTransport:
    """In-memory JSON-RPC 2.0 MCP transport that records every tool call."""

    def __init__(self, handler=None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.closed = False
        self._handler = handler
        self._responses: list[dict[str, Any] | Exception] = []

    def send(self, payload: dict[str, Any]) -> None:
        if self.closed:
            raise CuaDriverError("transport closed")
        self.sent.append(payload)
        method = payload.get("method")
        if "id" not in payload:
            return
        req_id = payload["id"]
        if method == "initialize":
            self._responses.append(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "fake"}},
                }
            )
            return
        if method == "tools/call":
            params = payload["params"]
            name = params["name"]
            args = params["arguments"]
            self.calls.append((name, args))
            if self._handler is not None:
                reply = self._handler(req_id, name, args)
                if isinstance(reply, Exception):
                    self._responses.append(reply)
                elif isinstance(reply, list):
                    self._responses.extend(reply)
                else:
                    self._responses.append(reply)
                return
            self._responses.append(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": json.dumps({"ok": True})}]},
                }
            )
            return
        self._responses.append(
            {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"unknown method {method}"}}
        )

    def recv(self, timeout_s: float) -> dict[str, Any]:
        del timeout_s
        if not self._responses:
            raise CuaDriverTimeoutError("timed out")
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


def _make_tar_bytes(files: dict[str, bytes], *, symlink: tuple[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
        if symlink is not None:
            link = tarfile.TarInfo(name=symlink[0])
            link.type = tarfile.SYMTYPE
            link.linkname = symlink[1]
            tf.addfile(link)
    return buf.getvalue()


def _make_zip_bytes(files: dict[str, bytes], *, symlink_name: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
        if symlink_name is not None:
            zi = zipfile.ZipInfo(symlink_name)
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, "target")
    return buf.getvalue()


def _png_b64(width: int, height: int, color: tuple[int, int, int] = (20, 40, 60)) -> str:
    img = Image.new("RGB", (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _sample_frame(w: int = 1000, h: int = 500, *, ox: float = 0.0, oy: float = 0.0, scale: float = 1.0) -> Frame:
    return Frame(
        jpeg=b"",
        width=w,
        height=h,
        t=0.0,
        display=DisplayGeometry(1, ox, oy, float(w), float(h), scale),
    )


# ------------------------------------------------------------------ release & installer
def test_release_table_platforms_and_checksums():
    mac_arm = release_for_host("darwin", "arm64")
    mac_x64 = release_for_host("darwin", "x86_64")
    assert mac_arm is not None and mac_arm == mac_x64
    assert mac_arm.version == CUA_DRIVER_VERSION
    assert mac_arm.archive_format == "tar.gz"
    assert len(mac_arm.sha256) == 64 and mac_arm.size_bytes > 0
    assert mac_arm.url.startswith("https://github.com/trycua/cua/releases/download/")

    lin_x64 = release_for_host("linux", "x86_64")
    lin_arm = release_for_host("linux2", "aarch64")
    win_x64 = release_for_host("win32", "AMD64")
    win_arm = release_for_host("win32", "ARM64")
    assert lin_x64 is not None and lin_x64.executable == "cua-driver"
    assert lin_arm is not None and "wayland-helper/winrects@cua/extension.js" in lin_arm.required_files
    assert win_x64 is not None and win_x64.archive_format == "zip" and win_x64.executable == "cua-driver.exe"
    assert win_arm is not None and "cua-driver-uia.exe" in win_arm.required_files
    assert release_for_host("freebsd", "x86_64") is None
    assert release_for_host("linux", "riscv64") is None


def test_resolve_binary_priority_and_offline_refusal(monkeypatch, tmp_path):
    monkeypatch.delenv(CUA_DRIVER_PATH_ENV, raising=False)
    monkeypatch.setattr("shutil.which", lambda _: None)

    # Without auto-install, missing binary fails with a clear message and makes no network calls.
    with pytest.raises(CuaDriverInstallError, match="not found"):
        resolve_binary(data_dir=tmp_path, auto_install=False)

    # Cached pinned release is picked up automatically.
    rel = release_for_host("darwin", "arm64")
    assert rel is not None
    cached = tmp_path / "tools" / "cua-driver" / rel.version / rel.executable
    cached.parent.mkdir(parents=True)
    cached.write_bytes(b"#!/bin/sh\n")
    cached.chmod(0o755)
    assert resolve_binary(data_dir=tmp_path, release=rel) == cached

    # CUA_DRIVER_PATH overrides cached install and PATH.
    env_bin = tmp_path / "env-cua-driver"
    env_bin.write_bytes(b"#!/bin/sh\n")
    env_bin.chmod(0o755)
    monkeypatch.setenv(CUA_DRIVER_PATH_ENV, str(env_bin))
    assert resolve_binary(data_dir=tmp_path, release=rel) == env_bin

    # Explicit path overrides CUA_DRIVER_PATH.
    explicit = tmp_path / "explicit-cua-driver"
    explicit.write_bytes(b"#!/bin/sh\n")
    explicit.chmod(0o755)
    assert resolve_binary(explicit_path=explicit, data_dir=tmp_path, release=rel) == explicit

    # Non-existent or non-executable explicit path is rejected.
    with pytest.raises(CuaDriverInstallError, match="not an existing file"):
        resolve_binary(explicit_path=tmp_path / "missing")
    if sys.platform != "win32":
        non_exec = tmp_path / "plain.txt"
        non_exec.write_text("hi", encoding="utf-8")
        non_exec.chmod(0o644)
        with pytest.raises(CuaDriverInstallError, match="not executable"):
            resolve_binary(explicit_path=non_exec)


def test_install_pinned_release_tar_and_zip_verified_offline(tmp_path):
    # Tarball install with redirect across allowed GitHub hosts + old-version cleanup.
    tar_bytes = _make_tar_bytes({"cua-driver": b"#!/bin/sh\necho ok\n", "cua-cursor-theme": b"theme"})
    tar_rel = CuaDriverRelease(
        version="0.77.1",
        archive_name="cua-driver-test.tar.gz",
        archive_format="tar.gz",
        url="https://github.com/trycua/cua/releases/download/cua-driver-rs-v0.77.1/cua-driver-test.tar.gz",
        size_bytes=len(tar_bytes),
        sha256=hashlib.sha256(tar_bytes).hexdigest(),
        executable="cua-driver",
        required_files=("cua-driver", "cua-cursor-theme"),
    )
    old_dir = tmp_path / "tools" / "cua-driver" / "0.34.0"
    old_dir.mkdir(parents=True)
    (old_dir / "cua-driver").write_bytes(b"old")

    seen_urls: list[str] = []

    def tar_handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.host == "github.com":
            return httpx.Response(
                302,
                headers={"location": "https://objects.githubusercontent.com/releases/cua-driver-test.tar.gz"},
            )
        return httpx.Response(200, content=tar_bytes)

    exe = install_pinned_release(tmp_path, release=tar_rel, transport=httpx.MockTransport(tar_handler))
    assert exe.is_file()
    assert len(seen_urls) == 2
    assert not old_dir.exists()
    # Second call returns the cached executable without touching the network.
    assert (
        install_pinned_release(tmp_path, release=tar_rel, transport=httpx.MockTransport(lambda _: pytest.fail())) == exe
    )

    # Zip install (Windows layout).
    zip_root = tmp_path / "win-home"
    zip_bytes = _make_zip_bytes(
        {
            "cua-driver.exe": b"MZ-driver",
            "cua-driver-uia.exe": b"MZ-uia",
            "cua-cursor-theme.exe": b"MZ-theme",
        }
    )
    zip_rel = CuaDriverRelease(
        version="0.77.1",
        archive_name="cua-driver-test.zip",
        archive_format="zip",
        url="https://github.com/trycua/cua/releases/download/cua-driver-rs-v0.77.1/cua-driver-test.zip",
        size_bytes=len(zip_bytes),
        sha256=hashlib.sha256(zip_bytes).hexdigest(),
        executable="cua-driver.exe",
        required_files=("cua-driver.exe", "cua-driver-uia.exe", "cua-cursor-theme.exe"),
    )
    win_exe = install_pinned_release(
        zip_root,
        release=zip_rel,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, content=zip_bytes)),
    )
    assert win_exe.is_file()
    assert (win_exe.parent / "cua-driver-uia.exe").is_file()


def test_install_rejects_bad_checksum_size_host_and_unsafe_archives(tmp_path):
    good = _make_tar_bytes({"cua-driver": b"bin"})
    base = CuaDriverRelease(
        version="0.77.1",
        archive_name="test.tar.gz",
        archive_format="tar.gz",
        url="https://github.com/trycua/cua/releases/download/v/test.tar.gz",
        size_bytes=len(good),
        sha256="0" * 64,
        executable="cua-driver",
        required_files=("cua-driver",),
    )

    # Bad SHA-256 leaves nothing installed.
    with pytest.raises(CuaDriverInstallError, match="SHA-256"):
        install_pinned_release(
            tmp_path / "bad-sha",
            release=base,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=good)),
        )
    assert not (tmp_path / "bad-sha" / "tools" / "cua-driver" / "0.77.1").exists()

    # Oversized payload rejected while streaming.
    with pytest.raises(CuaDriverInstallError, match="exceeded"):
        install_pinned_release(
            tmp_path / "too-big",
            release=base,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=good + b"extra")),
        )

    # Non-GitHub host or cleartext HTTP refused.
    bad_host = CuaDriverRelease(**{**base.__dict__, "url": "https://example.com/cua-driver.tar.gz"})
    with pytest.raises(CuaDriverInstallError, match="restricted to GitHub"):
        install_pinned_release(tmp_path / "bad-host", release=bad_host)

    # Redirect to non-GitHub host refused.
    with pytest.raises(CuaDriverInstallError, match="restricted to GitHub"):
        install_pinned_release(
            tmp_path / "bad-redir",
            release=base,
            transport=httpx.MockTransport(
                lambda _: httpx.Response(302, headers={"location": "https://example.com/evil.tar.gz"})
            ),
        )

    # Path traversal in tarball refused.
    traversal = _make_tar_bytes({"../escape": b"bad", "cua-driver": b"bin"})
    trav_rel = CuaDriverRelease(
        **{**base.__dict__, "size_bytes": len(traversal), "sha256": hashlib.sha256(traversal).hexdigest()}
    )
    with pytest.raises(CuaDriverInstallError, match="unsafe entry"):
        install_pinned_release(
            tmp_path / "trav",
            release=trav_rel,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=traversal)),
        )

    # Symlink in tarball refused.
    sym_tar = _make_tar_bytes({"cua-driver": b"bin"}, symlink=("link", "/etc/passwd"))
    sym_rel = CuaDriverRelease(
        **{**base.__dict__, "size_bytes": len(sym_tar), "sha256": hashlib.sha256(sym_tar).hexdigest()}
    )
    with pytest.raises(CuaDriverInstallError, match="unsafe entry"):
        install_pinned_release(
            tmp_path / "sym",
            release=sym_rel,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=sym_tar)),
        )

    # Symlink in zip refused.
    sym_zip = _make_zip_bytes({"cua-driver.exe": b"bin"}, symlink_name="evil-link")
    sym_zip_rel = CuaDriverRelease(
        version="0.77.1",
        archive_name="test.zip",
        archive_format="zip",
        url="https://github.com/trycua/cua/releases/download/v/test.zip",
        size_bytes=len(sym_zip),
        sha256=hashlib.sha256(sym_zip).hexdigest(),
        executable="cua-driver.exe",
        required_files=("cua-driver.exe",),
    )
    with pytest.raises(CuaDriverInstallError, match="unsafe entry"):
        install_pinned_release(
            tmp_path / "sym-zip",
            release=sym_zip_rel,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=sym_zip)),
        )

    # Missing required file refused.
    incomplete = _make_tar_bytes({"cua-driver": b"bin"})
    inc_rel = CuaDriverRelease(
        **{
            **base.__dict__,
            "size_bytes": len(incomplete),
            "sha256": hashlib.sha256(incomplete).hexdigest(),
            "required_files": ("cua-driver", "cua-cursor-theme"),
        }
    )
    with pytest.raises(CuaDriverInstallError, match="missing required file"):
        install_pinned_release(
            tmp_path / "incomplete",
            release=inc_rel,
            transport=httpx.MockTransport(lambda _: httpx.Response(200, content=incomplete)),
        )


# ------------------------------------------------------------------ stdio MCP client
def test_client_handshake_notifications_errors_and_timeouts():
    def handler(req_id, name, args):
        if name == "notify_then_ok":
            return [
                {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"progress": 1}},
                {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "ok"}]}},
            ]
        if name == "tool_fail":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"isError": True, "content": [{"type": "text", "text": "window not found"}]},
            }
        if name == "rpc_fail":
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": "daemon unreachable"}}
        if name == "slow":
            return CuaDriverTimeoutError("timed out waiting for cua-driver")
        return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "ok"}]}}

    transport = FakeTransport(handler)
    client = CuaDriverClient(transport=transport, session_label="sess-1")

    res = client.call_tool("notify_then_ok", {"x": 1})
    assert res["content"][0]["text"] == "ok"
    assert [m["method"] for m in transport.sent[:4]] == [
        "initialize",
        "notifications/initialized",
        "tools/call",
        "tools/call",
    ]
    assert transport.calls[0] == ("set_agent_cursor_enabled", {"session": "sess-1", "enabled": False})
    assert transport.calls[1] == ("notify_then_ok", {"x": 1, "session": "sess-1"})

    # Spawn command always passes --no-overlay by default so direct mode never renders an overlay.
    spawn_client = CuaDriverClient(binary_path="/opt/bin/cua-driver")
    assert spawn_client._spawn_command() == ["/opt/bin/cua-driver", "mcp", "--no-overlay"]
    assert CuaDriverClient(binary_path="/opt/bin/cua-driver", disable_cursor_overlay=False)._spawn_command() == [
        "/opt/bin/cua-driver",
        "mcp",
    ]

    # Direct mode may report facility_unavailable on set_agent_cursor_enabled; startup still succeeds.
    def direct_handler(req_id, name, args):
        if name == "set_agent_cursor_enabled":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"isError": True, "content": [{"type": "text", "text": "facility_unavailable"}]},
            }
        return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "ok"}]}}

    direct_transport = FakeTransport(direct_handler)
    direct_client = CuaDriverClient(transport=direct_transport, session_label="direct-1")
    assert direct_client.call_tool("click", {"x": 1, "y": 2})["content"][0]["text"] == "ok"

    with pytest.raises(CuaDriverError, match="window not found"):
        client.call_tool("tool_fail")

    with pytest.raises(CuaDriverError, match="daemon unreachable"):
        client.call_tool("rpc_fail")

    with pytest.raises(CuaDriverTimeoutError):
        client.call_tool("slow")
    assert transport.closed  # timeout tears down the desynchronized transport

    client.close()
    with pytest.raises(CuaDriverError, match="closed"):
        client.call_tool("click")


def test_stdio_subprocess_transport_real_local_stub_and_clean_shutdown(tmp_path):
    """Run a tiny local Python MCP echo server over stdio (no OS input, no network)."""
    stub = tmp_path / "fake_cua_driver.py"
    stub.write_text(
        textwrap.dedent(
            """\
            import json, sys, time
            for raw in sys.stdin:
                msg = json.loads(raw)
                if "id" not in msg:
                    continue
                if msg["method"] == "initialize":
                    reply = {"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": "2024-11-05"}}
                elif msg["method"] == "tools/call":
                    name = msg["params"]["name"]
                    args = msg["params"]["arguments"]
                    if name == "hang":
                        time.sleep(5.0)
                        continue
                    reply = {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "result": {"content": [{"type": "text", "text": json.dumps({"tool": name, "args": args})}]},
                    }
                else:
                    reply = {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "unknown"}}
                sys.stdout.write(json.dumps(reply) + "\\n")
                sys.stdout.flush()
            """
        ),
        encoding="utf-8",
    )
    transport = StdioSubprocessTransport([sys.executable, str(stub)])
    client = CuaDriverClient(transport=transport, timeout_s=2.0, session_label="sub-test")
    result = client.call_tool("click", {"x": 42, "y": 84, "delivery_mode": "background"})
    echo = json.loads(result["content"][0]["text"])
    assert echo["tool"] == "click"
    assert echo["args"]["x"] == 42 and echo["args"]["y"] == 84

    # Timeout closes and terminates only its own child process.
    with pytest.raises(CuaDriverTimeoutError):
        client.call_tool("hang", timeout_s=0.1)
    assert transport._proc.poll() is not None
    client.close()


# ------------------------------------------------------------------ backend & executor
def test_cua_driver_backend_all_actions_through_executor():
    transport = FakeTransport()
    client = CuaDriverClient(transport=transport, session_label="freefall")
    target = CuaDriverTarget(kind="window", pid=4242, window_id=9001, origin_x=100.0, origin_y=50.0, scale=2.0)
    backend = CuaDriverBackend(client=client, target=target, delivery_mode="background")
    ex = Executor(backend, SessionClock(), KillSwitch(), live=True)
    frame = _sample_frame(1000, 500)

    # Single click -> exact single background click, NO move_cursor!
    res = asyncio.run(ex.execute(parse_line("click 200 150"), frame))
    assert res.error is None and res.injected
    # First tool call hides the cua-driver agent cursor overlay for this session;
    # second tool call is the background click itself (no move_cursor).
    assert [c[0] for c in transport.calls] == ["set_agent_cursor_enabled", "click"]
    assert transport.calls[0][1] == {"session": "freefall", "enabled": False}
    name, args = transport.calls[-1]
    assert name == "click"
    assert args["delivery_mode"] == "background"
    assert args["target"] == {"kind": "window", "pid": 4242, "window_id": 9001}
    assert "scope" not in args and "pid" not in args and "window_id" not in args
    assert args["button"] == "left" and args["count"] == 1
    # Mapping.to_global(200, 150) = (200.5, 150.5); ((200.5 - 100)*2, (150.5 - 50)*2) = (201.0, 201.0)
    assert (args["x"], args["y"]) == (201.0, 201.0)

    # Double click -> single click(count=2), not two separate click calls.
    transport.calls.clear()
    res = asyncio.run(ex.execute(parse_line("double 200 150"), frame))
    assert res.error is None
    assert len(transport.calls) == 1
    assert transport.calls[0][0] == "click" and transport.calls[0][1]["count"] == 2

    # Right click
    transport.calls.clear()
    res = asyncio.run(ex.execute(parse_line("click 200 150 right"), frame))
    assert res.error is None
    assert len(transport.calls) == 1
    assert transport.calls[0][0] == "click" and transport.calls[0][1]["button"] == "right"

    # Standalone move -> move_cursor
    transport.calls.clear()
    res = asyncio.run(ex.execute(parse_line("move 300 200"), frame))
    assert res.error is None
    assert len(transport.calls) == 1
    assert transport.calls[0][0] == "move_cursor"
    assert (transport.calls[0][1]["x"], transport.calls[0][1]["y"]) == (401.0, 301.0)

    # Drag -> single atomic drag(from_x, from_y, to_x, to_y)
    transport.calls.clear()
    res = asyncio.run(ex.execute(parse_line("drag 150 100 350 250"), frame))
    assert res.error is None
    assert len(transport.calls) == 1
    d_name, d_args = transport.calls[0]
    assert d_name == "drag"
    assert (d_args["from_x"], d_args["from_y"]) == (101.0, 101.0)
    assert (d_args["to_x"], d_args["to_y"]) == (501.0, 401.0)
    assert d_args["delivery_mode"] == "background"

    # Scroll (vertical + horizontal, checking CGEvent -> cua-driver sign mapping)
    transport.calls.clear()
    res = asyncio.run(ex.execute(parse_line("scroll 200 150 80 120"), frame))
    assert res.error is None
    assert len(transport.calls) == 2
    assert transport.calls[0][0] == "scroll" and transport.calls[0][1]["direction"] == "down"
    assert transport.calls[0][1]["amount"] == 3
    assert transport.calls[1][0] == "scroll" and transport.calls[1][1]["direction"] == "right"
    assert transport.calls[1][1]["amount"] == 2

    # Type text (unicode chunks)
    transport.calls.clear()
    res = asyncio.run(ex.execute(parse_line('type "hello background"'), frame))
    assert res.error is None
    assert [c[0] for c in transport.calls] == ["type_text"]
    assert transport.calls[0][1]["text"] == "hello background"

    # Hotkey chord -> single hotkey call
    transport.calls.clear()
    res = asyncio.run(ex.execute(parse_line("press cmd+shift+k"), frame))
    assert res.error is None
    assert len(transport.calls) == 1
    assert transport.calls[0][0] == "hotkey"
    assert transport.calls[0][1]["keys"] == ["cmd", "shift", "k"]

    # Single key -> press_key
    transport.calls.clear()
    res = asyncio.run(ex.execute(parse_line("press return"), frame))
    assert res.error is None
    assert len(transport.calls) == 1
    assert transport.calls[0][0] == "press_key" and transport.calls[0][1]["key"] == "return"

    # Hold modifier + click + release modifier (no spurious modifier tap)
    transport.calls.clear()
    assert asyncio.run(ex.execute(parse_line("hold shift"), frame)).error is None
    assert transport.calls == []
    assert asyncio.run(ex.execute(parse_line("click 200 150"), frame)).error is None
    assert asyncio.run(ex.execute(parse_line("release shift"), frame)).error is None
    assert len(transport.calls) == 1
    assert transport.calls[0][0] == "click" and transport.calls[0][1]["modifier"] == ["shift"]

    backend.close()
    assert not transport.closed  # borrowed client stays open until its owner closes it


def test_desktop_scope_and_killswitch_aborts_uncommitted_gesture():
    transport = FakeTransport()
    client = CuaDriverClient(transport=transport)
    backend = CuaDriverBackend(client=client, target=CuaDriverTarget(kind="desktop", scale=2.0))
    ks = KillSwitch()
    ex = Executor(backend, SessionClock(), ks, live=True)
    frame = _sample_frame(500, 400)

    # Desktop click sends structured desktop target and scales points -> backing pixels.
    res = asyncio.run(ex.execute(parse_line("click 100 50"), frame))
    assert res.error is None
    assert [c[0] for c in transport.calls] == ["set_agent_cursor_enabled", "click"]
    assert transport.calls[-1][1]["target"] == {"kind": "desktop", "display_id": "primary"}
    assert "scope" not in transport.calls[-1][1]
    assert (transport.calls[-1][1]["x"], transport.calls[-1][1]["y"]) == (201.0, 101.0)

    # Kill switch mid-drag aborts the buffered press and sends ZERO calls.
    transport.calls.clear()
    orig_post = backend.post

    def trigger_on_drag(ev: OSEvent) -> None:
        orig_post(ev)
        if ev.kind == "mouse_drag":
            ks.trigger("esc x2")

    backend.post = trigger_on_drag  # type: ignore[method-assign]
    res = asyncio.run(ex.execute(parse_line("drag 10 10 200 200"), frame))
    assert res.error == "stopped by kill switch"
    assert transport.calls == []
    assert not ex.held.button and not ex.held.keys


def test_dry_run_and_safety_gate_remain_intact(monkeypatch):
    import brain_host

    brain_host.as_brain_host(monkeypatch, "macos")

    # Dry-run ALWAYS returns DryRunBackend even when cua-driver is selected.
    b = act_backend.make_input_backend(False, "cua-driver")
    assert isinstance(b, DryRunBackend)

    with pytest.raises(ValueError, match="unknown input backend"):
        act_backend.make_input_backend(False, "nope")

    # SafetyGate still gates quit/close shortcuts identically when paired with cua-driver:
    # with no confirmation callback it fails closed (deny); with one it asks before acting.
    gate_no_ui = SafetyGate(decider=None, live=True, confirmations=True, platform="macos")
    verdict = asyncio.run(gate_no_ui.check(parse_line("press cmd+q")))
    assert verdict.action == "deny"

    asked: list[str] = []

    async def confirm_cb(cmd, reason):
        asked.append(f"{cmd.verb}:{reason}")
        return False

    gate_with_ui = SafetyGate(decider=None, confirm=confirm_cb, live=True, confirmations=True, platform="macos")
    verdict2 = asyncio.run(gate_with_ui.check(parse_line("press cmd+q")))
    assert verdict2.action == "deny" and len(asked) == 1


def test_resolve_window_target_pid_wid_and_app_lookup():
    assert parse_window_spec("123:456") == (123, 456)
    assert parse_window_spec("Google Chrome") is None

    def handler(req_id, name, args):
        if name == "set_agent_cursor_enabled":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": "ok"}]}}
        assert name == "list_windows"
        if args["app"] == "Google Chrome":
            payload = {
                "windows": [
                    {
                        "pid": 777,
                        "window_id": 888,
                        "app": "Google Chrome",
                        "bounds": {"x": 40, "y": 60, "width": 1200, "height": 800},
                    }
                ]
            }
        else:
            payload = {"windows": []}
        return {"jsonrpc": "2.0", "id": req_id, "result": {"structuredContent": payload}}

    client = CuaDriverClient(transport=FakeTransport(handler))
    direct = resolve_window_target(client, "100:200", scale=2.0)
    assert direct.kind == "window" and direct.pid == 100 and direct.window_id == 200 and direct.scale == 2.0

    found = resolve_window_target(client, "Google Chrome", scale=2.0)
    assert found.pid == 777 and found.window_id == 888
    assert (found.origin_x, found.origin_y) == (40.0, 60.0) and found.app_name == "Google Chrome"

    with pytest.raises(CuaDriverError, match="no window matched"):
        resolve_window_target(client, "MissingApp")


# ------------------------------------------------------------------ capture backend
def test_cua_driver_capture_backend_window_and_desktop():
    png = _png_b64(400, 200)

    def handler(req_id, name, args):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"content": [{"type": "image", "mimeType": "image/png", "data": png}]},
        }

    transport = FakeTransport(handler)
    client = CuaDriverClient(transport=transport)

    # Window capture calls get_window_state with AX tree disabled and downscales to max_edge.
    win_target = CuaDriverTarget(kind="window", pid=111, window_id=222)
    cap = capture_backends.make_backend("cua-driver", client=client, target=win_target)
    display = DisplayGeometry(0, 10.0, 20.0, 1512.0, 982.0, 2.0)
    img = cap.grab(display, max_edge=200)
    assert img.size == (200, 100)
    assert (display.x, display.y, display.width_pt, display.height_pt, display.scale) == (0.0, 0.0, 200.0, 100.0, 1.0)
    assert transport.calls[-1][0] == "get_window_state"
    assert transport.calls[-1][1]["include_accessibility_tree"] is False
    assert transport.calls[-1][1]["pid"] == 111 and transport.calls[-1][1]["window_id"] == 222

    # Desktop capture calls get_desktop_state.
    desk_cap = capture_backends.make_backend("cua-driver", client=client)
    img2 = desk_cap.grab(display, max_edge=400)
    assert img2.size == (400, 200)
    assert transport.calls[-1][0] == "get_desktop_state"

    # --exclude-app is refused cleanly rather than silently ignored.
    with pytest.raises(capture_backends.CaptureError, match="exclude-app"):
        capture_backends.make_backend("cua-driver", ["com.example.vault"], client=client)


# ------------------------------------------------------------------ config & CLI
def test_config_cwd_untrusted_and_env_override(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv(CUA_DRIVER_PATH_ENV, raising=False)
    monkeypatch.delenv("FREEFALL_INPUT_BACKEND", raising=False)
    # A cloned repo's ./freefall.toml must never switch backends, pick a binary,
    # enable downloads, or retarget input.
    (tmp_path / "freefall.toml").write_text(
        textwrap.dedent(
            """\
            input_backend = "cua-driver"
            cua_driver_path = "/bin/echo"
            cua_driver_window = "1:2"
            cua_driver_delivery = "foreground"
            cua_driver_auto_install = true
            """
        ),
        encoding="utf-8",
    )
    cfg = load_config()
    assert cfg.input_backend == "auto"
    assert cfg.cua_driver_path == ""
    assert cfg.cua_driver_window == ""
    assert cfg.cua_driver_delivery == "background"
    assert cfg.cua_driver_auto_install is False

    # Explicit --config and CUA_DRIVER_PATH are trusted.
    trusted = tmp_path / "user.toml"
    trusted.write_text('input_backend = "cua-driver"\ncua_driver_window = "10:20"\n', encoding="utf-8")
    monkeypatch.setenv(CUA_DRIVER_PATH_ENV, "/usr/local/bin/cua-driver")
    cfg2 = load_config(trusted)
    assert cfg2.input_backend == "cua-driver"
    assert cfg2.cua_driver_window == "10:20"
    assert cfg2.cua_driver_path == "/usr/local/bin/cua-driver"

    with pytest.raises(ConfigError, match="input_backend"):
        load_config(trusted, overrides={"input_backend": "bogus"})
    with pytest.raises(ConfigError, match="cua_driver_delivery"):
        load_config(trusted, overrides={"cua_driver_delivery": "bogus"})


def test_cli_parser_cua_driver_flags():
    parser = cli.build_parser()
    args = parser.parse_args(
        [
            "run",
            "--backend",
            "cua-driver",
            "--capture-backend",
            "cua-driver",
            "--cua-window",
            "Google Chrome",
            "--cua-delivery",
            "background",
            "--cua-driver-path",
            "/opt/bin/cua-driver",
            "--cua-auto-install",
            "--text",
            "click submit",
        ]
    )
    assert args.backend == "cua-driver"
    assert args.capture_backend == "cua-driver"
    assert args.cua_window == "Google Chrome"
    assert args.cua_delivery == "background"
    assert args.cua_driver_path == "/opt/bin/cua-driver"
    assert args.cua_auto_install is True
    assert args.live is False  # dry-run stays the default


def test_cli_run_end_to_end_with_fake_cua_driver_stub(monkeypatch, tmp_path):
    """Run `freefall run --live --backend cua-driver --capture-backend cua-driver`
    against a local Python MCP stub (no real OS input, no real display capture)."""
    from types import SimpleNamespace

    from freefall import providers
    from freefall.act import focus, interrupt
    from freefall.capture import displays
    from freefall.providers.fake import FakeProvider

    log_file = tmp_path / "calls.jsonl"
    png_b64 = _png_b64(320, 200)
    stub_py = tmp_path / "stub_cua_driver.py"
    stub_py.write_text(
        textwrap.dedent(
            f"""\
            import json, sys
            log_path = {str(log_file)!r}
            png = {png_b64!r}
            for raw in sys.stdin:
                msg = json.loads(raw)
                if "id" not in msg:
                    continue
                method = msg["method"]
                if method == "initialize":
                    reply = {{"jsonrpc": "2.0", "id": msg["id"], "result": {{"protocolVersion": "2024-11-05"}}}}
                elif method == "tools/call":
                    name = msg["params"]["name"]
                    args = msg["params"]["arguments"]
                    with open(log_path, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps({{"name": name, "args": args}}) + "\\n")
                    if name == "list_windows":
                        payload = {{"windows": [{{"pid": 500, "window_id": 600, "app": "DemoBrowser", "bounds": {{"x": 10, "y": 20}}}}]}}
                        reply = {{"jsonrpc": "2.0", "id": msg["id"], "result": {{"structuredContent": payload}}}}
                    elif name == "get_window_state":
                        reply = {{
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "result": {{"content": [{{"type": "image", "mimeType": "image/png", "data": png}}]}},
                        }}
                    else:
                        reply = {{
                            "jsonrpc": "2.0",
                            "id": msg["id"],
                            "result": {{"content": [{{"type": "text", "text": json.dumps({{"ok": True}})}}]}},
                        }}
                else:
                    reply = {{"jsonrpc": "2.0", "id": msg["id"], "error": {{"code": -32601, "message": "unknown"}}}}
                sys.stdout.write(json.dumps(reply) + "\\n")
                sys.stdout.flush()
            """
        ),
        encoding="utf-8",
    )
    if sys.platform == "win32":
        wrapper = tmp_path / "cua-driver.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{stub_py}" %*\r\n', encoding="utf-8")
    else:
        wrapper = tmp_path / "cua-driver"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{stub_py}" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)

    provider = FakeProvider()
    turns = 0

    async def stream(*args, images, **kwargs):
        nonlocal turns
        turns += 1
        if turns == 1:
            yield 'click 120 80\ndone "clicked in background"\n'
        else:
            yield 'done "verified"\n'

    provider.stream = stream

    class FakeMonitor:
        error = None

        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            return self

        def stop(self):
            pass

        def idle_for(self):
            return 10.0

    monkeypatch.setattr(providers, "get_provider", lambda *_: provider)
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))
    monkeypatch.setattr(focus, "make_front_app", lambda: None)
    monkeypatch.setattr(interrupt, "UserInputMonitor", FakeMonitor)

    cfg = cli.Config(
        provider="ollama:stub",
        decider="local",
        fps=50.0,
        runs_dir=str(tmp_path / "runs"),
        data_dir=str(tmp_path / "data"),
        input_backend="cua-driver",
        cua_driver_path=str(wrapper),
        cua_driver_window="DemoBrowser",
        cua_driver_delivery="background",
    )
    monkeypatch.setattr(cli, "load_config", lambda *_, **__: cfg)
    args = SimpleNamespace(
        live=True,
        yes_live=True,
        no_tap=False,
        no_confirm=False,
        quiet=True,
        voice=False,
        voice_file=None,
        text="click the background button",
        capture_backend="cua-driver",
        backend="cua-driver",
        cua_window="DemoBrowser",
        cua_delivery="background",
        cua_driver_path=str(wrapper),
        cua_auto_install=False,
    )
    rc = asyncio.run(cli._run_async(args, cfg))
    assert rc == 0
    recorded = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    names = [entry["name"] for entry in recorded]
    assert names[0] == "set_agent_cursor_enabled"
    assert recorded[0]["args"] == {"session": "freefall", "enabled": False}
    assert "list_windows" in names
    assert "get_window_state" in names
    clicks = [entry["args"] for entry in recorded if entry["name"] == "click"]
    assert len(clicks) == 1
    assert clicks[0]["target"] == {"kind": "window", "pid": 500, "window_id": 600}
    assert "scope" not in clicks[0] and "pid" not in clicks[0] and "window_id" not in clicks[0]
    assert clicks[0]["delivery_mode"] == "background"
    # Window-local screenshot pixels stay 1:1 (no desktop offset or Retina distortion).
    assert (clicks[0]["x"], clicks[0]["y"]) == (120.5, 80.5)
