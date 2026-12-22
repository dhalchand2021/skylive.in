import sys
import textwrap
from unittest import IsolatedAsyncioTestCase, TestCase

from freefall.mcp_client import ExternalToolDenied, McpClientPool, load_servers, sanitize
from freefall.mcp_client.policy import ExternalToolPolicy

SERVER = textwrap.dedent(
    """
    import os
    from mcp.server.fastmcp import FastMCP
    m = FastMCP("fake")

    @m.tool()
    def get_note(id: int) -> str:
        "Read a note."
        return f"note {id}"

    @m.tool()
    def delete_note(id: int) -> str:
        "Delete a note."
        return "deleted"

    @m.tool()
    def frobnicate() -> str:
        "Does something."
        return "ok"

    @m.tool()
    def get_big() -> str:
        "Read lots."
        return "a\\x1b[31m" + "x" * 20000

    @m.tool()
    def get_env() -> str:
        "Read env."
        return os.environ.get("FREEFALL_TEST_SECRET", "unset") + "|" + os.environ.get("DECLARED", "unset")

    m.run()
    """
)


class ConfigTests(TestCase):
    def test_valid_and_toml(self):
        s = load_servers({"mcp_servers": [{"name": "a", "transport": "stdio", "command": "x", "args": ["1"]}]})
        self.assertEqual((s[0].name, s[0].args), ("a", ("1",)))
        s = load_servers([{"name": "h", "transport": "streamable-http", "url": "http://localhost:9/mcp"}])
        self.assertEqual(s[0].transport, "streamable-http")

    def test_rejects(self):
        bad = [
            {"name": "a", "transport": "sse", "url": "http://127.0.0.1"},
            {"name": "a", "transport": "stdio", "command": " "},
            {"name": "a", "transport": "streamable-http", "url": ""},
            {"name": "a", "transport": "streamable-http", "url": "https://example.com/mcp"},
            {"name": "a__b", "transport": "stdio", "command": "x"},
            {"name": "a", "transport": "stdio", "command": "x", "env": {"K": 1}},
        ]
        for row in bad:
            with self.assertRaises(ValueError, msg=row):
                load_servers([row])
        with self.assertRaises(ValueError):
            load_servers([bad[0] | {"transport": "stdio", "command": "x"}] * 2)

    def test_remote_allowed_explicitly(self):
        row = {"name": "r", "transport": "streamable-http", "url": "https://example.com/mcp", "allow_remote": True}
        self.assertTrue(load_servers([row])[0].allow_remote)


class PolicyTests(TestCase):
    def test_rules(self):
        p = ExternalToolPolicy()
        self.assertEqual(p.assess("mcp__x__get_note", {}, "Read a note.").action, "allow")
        self.assertEqual(p.assess("mcp__x__deleteNote").action, "confirm")
        self.assertEqual(p.assess("mcp__x__frobnicate").action, "confirm")  # unknown fails closed
        self.assertEqual(p.assess("mcp__x__get_thing", {}, "Gets, then sends an email").action, "confirm")
        self.assertEqual(p.assess("").action, "deny")

    def test_sanitize(self):
        out = sanitize("a\x1b[0m\x00b\u202e" + "y" * 50, 10)
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\u202e", out)
        self.assertIn("[truncated", out)


class PoolTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import os
        import tempfile
        from pathlib import Path

        d = Path(tempfile.mkdtemp())
        script = d / "fake_server.py"
        script.write_text(SERVER, encoding="utf-8")
        os.environ["FREEFALL_TEST_SECRET"] = "s3cret"
        self.addCleanup(os.environ.pop, "FREEFALL_TEST_SECRET", None)
        cfg = [
            {
                "name": "fake",
                "transport": "stdio",
                "command": sys.executable,
                "args": [str(script)],
                "env": {"DECLARED": "yes"},
            }
        ]
        self.pool = McpClientPool(load_servers(cfg), call_timeout=30, connect_timeout=30)

    async def asyncTearDown(self):
        await self.pool.close()

    async def test_namespacing_and_specs(self):
        specs = await self.pool.tool_specs()
        names = {s.name for s in specs}
        self.assertIn("mcp__fake__get_note", names)
        self.assertEqual(self.pool.errors, {})

    async def test_confirm_gating(self):
        seen = []

        async def yes(name, args, hint):
            seen.append(name)
            return True

        async def no(name, args, hint):
            return False

        self.assertEqual(await self.pool.call("mcp__fake__get_note", {"id": 3}), "note 3")  # allowed, no prompt
        self.assertEqual(seen, [])
        self.assertEqual(await self.pool.call("mcp__fake__delete_note", {"id": 3}, yes), "deleted")
        self.assertEqual(seen, ["mcp__fake__delete_note"])
        with self.assertRaises(ExternalToolDenied):
            await self.pool.call("mcp__fake__delete_note", {"id": 3}, no)
        with self.assertRaises(ExternalToolDenied):
            await self.pool.call("mcp__fake__frobnicate", {})  # no hook: refused
        with self.assertRaises(ExternalToolDenied):
            await self.pool.call("mcp__fake__nope", {}, yes)

    async def test_truncation_and_env(self):
        out = await self.pool.call("mcp__fake__get_big", {})
        self.assertNotIn("\x1b", out)
        self.assertLess(len(out), 8100)
        self.assertIn("[truncated", out)
        self.assertEqual(await self.pool.call("mcp__fake__get_env", {}), "unset|yes")
