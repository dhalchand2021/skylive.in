"""Lifecycle tests for McpClientPool: cross-task close, failed init, and cancellation."""

from __future__ import annotations

import asyncio
import ctypes
import os
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from unittest import IsolatedAsyncioTestCase

from freefall.mcp_client import McpClientPool, load_servers

PID_SERVER = textwrap.dedent(
    """
    import os, sys, time
    from pathlib import Path
    from mcp.server.fastmcp import FastMCP

    Path(sys.argv[1]).write_text(str(os.getpid()), encoding="utf-8")
    m = FastMCP("life")

    @m.tool()
    def get_ping() -> str:
        "Ping."
        return "pong"

    @m.tool()
    def get_slow() -> str:
        "Wait forever."
        Path(sys.argv[2]).write_text("in_tool", encoding="utf-8")
        time.sleep(30)
        return "done"

    m.run()
    """
)

EXIT_SERVER = textwrap.dedent(
    """
    import os, sys
    from pathlib import Path

    Path(sys.argv[1]).write_text(str(os.getpid()), encoding="utf-8")
    sys.exit(2)
    """
)

HANG_SERVER = textwrap.dedent(
    """
    import os, sys, time
    from pathlib import Path

    Path(sys.argv[1]).write_text(str(os.getpid()), encoding="utf-8")
    time.sleep(30)
    """
)


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


async def _wait_file(path: Path, timeout: float = 20.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
        await asyncio.sleep(0.05)
    raise AssertionError(f"timed out waiting for {path}")


async def _wait_pid_dead(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        await asyncio.sleep(0.05)
    return not _pid_alive(pid)


def _other_tasks() -> set[asyncio.Task]:
    cur = asyncio.current_task()
    return {t for t in asyncio.all_tasks() if t is not cur and not t.done()}


class LifecycleTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self._pools: list[McpClientPool] = []

    def _make_pool(self, name: str, script: Path, args: list[str], *, connect_timeout: float = 15.0) -> McpClientPool:
        cfg = load_servers(
            [{"name": name, "transport": "stdio", "command": sys.executable, "args": [str(script), *args]}]
        )
        pool = McpClientPool(cfg, connect_timeout=connect_timeout, call_timeout=15.0)
        self._pools.append(pool)
        return pool

    async def asyncTearDown(self):
        for p in self._pools:
            try:
                await p.close()
            except Exception:
                pass

    async def test_open_in_one_task_close_in_another(self):
        before = _other_tasks()
        script = self.dir / "srv.py"
        script.write_text(PID_SERVER, encoding="utf-8")
        pid_file = self.dir / "pid.txt"
        marker = self.dir / "marker.txt"
        pool = self._make_pool("life", script, [str(pid_file), str(marker)])

        open_task = asyncio.create_task(pool.list_tools())
        tools = await open_task
        self.assertTrue(any(n == "mcp__life__get_ping" for n, _ in tools))
        pid = int(await _wait_file(pid_file))
        self.assertTrue(_pid_alive(pid))

        close_task = asyncio.create_task(pool.close())
        await close_task
        self.assertTrue(await _wait_pid_dead(pid), f"child process {pid} still alive after cross-task close")
        await asyncio.sleep(0.05)
        self.assertEqual(_other_tasks() - before, set(), "stray tasks left running")

    async def test_init_server_exits_immediately(self):
        before = _other_tasks()
        script = self.dir / "exit.py"
        script.write_text(EXIT_SERVER, encoding="utf-8")
        pid_file = self.dir / "pid.txt"
        pool = self._make_pool("exit", script, [str(pid_file)])

        tools = await pool.list_tools()
        self.assertEqual(tools, [])
        self.assertIn("exit", pool.errors)
        pid = int(await _wait_file(pid_file))
        await pool.close()
        self.assertTrue(await _wait_pid_dead(pid), f"child process {pid} still alive")
        await asyncio.sleep(0.05)
        self.assertEqual(_other_tasks() - before, set(), "stray tasks left running")

    async def test_init_server_never_answers(self):
        before = _other_tasks()
        script = self.dir / "hang.py"
        script.write_text(HANG_SERVER, encoding="utf-8")
        pid_file = self.dir / "pid.txt"
        pool = self._make_pool("hang", script, [str(pid_file)], connect_timeout=0.8)

        tools = await pool.list_tools()
        self.assertEqual(tools, [])
        self.assertIn("hang", pool.errors)
        pid = int(await _wait_file(pid_file))
        await pool.close()
        self.assertTrue(await _wait_pid_dead(pid), f"child process {pid} still alive after init timeout")
        await asyncio.sleep(0.05)
        self.assertEqual(_other_tasks() - before, set(), "stray tasks left running")

    async def test_init_bad_command(self):
        before = _other_tasks()
        cfg = load_servers(
            [{"name": "bad", "transport": "stdio", "command": "nonexistent-freefall-mcp-cmd-xyz", "args": []}]
        )
        pool = McpClientPool(cfg, connect_timeout=5.0)
        self._pools.append(pool)

        tools = await pool.list_tools()
        self.assertEqual(tools, [])
        self.assertIn("bad", pool.errors)
        await pool.close()
        await asyncio.sleep(0.05)
        self.assertEqual(_other_tasks() - before, set(), "stray tasks left running")

    async def test_cancel_during_initialize(self):
        before = _other_tasks()
        script = self.dir / "hang_cancel.py"
        script.write_text(HANG_SERVER, encoding="utf-8")
        pid_file = self.dir / "pid.txt"
        pool = self._make_pool("hangc", script, [str(pid_file)], connect_timeout=30.0)

        t = asyncio.create_task(pool.list_tools())
        pid = int(await _wait_file(pid_file))
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
        await pool.close()
        self.assertTrue(await _wait_pid_dead(pid), f"child process {pid} still alive after cancel during init")
        await asyncio.sleep(0.05)
        self.assertEqual(_other_tasks() - before, set(), "stray tasks left running")

    async def test_cancel_during_tool_call(self):
        before = _other_tasks()
        script = self.dir / "slow.py"
        script.write_text(PID_SERVER, encoding="utf-8")
        pid_file = self.dir / "pid.txt"
        marker = self.dir / "marker.txt"
        pool = self._make_pool("slow", script, [str(pid_file), str(marker)])

        tools = await pool.list_tools()
        self.assertTrue(any(n == "mcp__slow__get_slow" for n, _ in tools))
        pid = int(await _wait_file(pid_file))

        call_task = asyncio.create_task(pool.call("mcp__slow__get_slow", {}))
        await _wait_file(marker)
        call_task.cancel()
        try:
            await call_task
        except asyncio.CancelledError:
            pass
        await pool.close()
        self.assertTrue(await _wait_pid_dead(pid), f"child process {pid} still alive after cancel during tool call")
        await asyncio.sleep(0.05)
        self.assertEqual(_other_tasks() - before, set(), "stray tasks left running")
