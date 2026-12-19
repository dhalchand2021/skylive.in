"""freefall-agent: other agents use FreeFall's desktop, over stdio MCP or the command line."""

from __future__ import annotations

import base64
import io
import json
import os
import queue
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "clients/linux-desk"))
import ff_mcp  # noqa: E402


class FakeHost:
    """Stands in for the assistant + desktop."""

    def __init__(self):
        self.log = []

    def ready(self):
        self.log.append(("ready",))

    def task(self, text, progress, should_stop, hold, inbox=None):
        self.log.append(("task", text))
        progress({"step": 1, "saw": "a page"})
        return {"reply": "Saved.", "tools": [{"name": "computer", "ok": True}]}

    def frame(self):
        return base64.b64encode(b"JPEG").decode(), 1280, 720

    def windows(self):
        return [{"app_name": "Files", "title": "Home", "focus": True}]

    def act(self, actions):
        self.log.append(("act", actions))
        return ["click at (1,2)"]

    def open(self, what):
        self.log.append(("open", what))
        return {"ok": what != "nope", "error": "no app"}

    def web(self, args):
        self.log.append(("web", args))
        return 0, "[1] link"

    def logins(self):
        return {"ok": True, "cookies": 3}


def talk(host, *messages, runtime=None):
    out = io.StringIO()
    srv = ff_mcp.Server(host, ff_mcp.Seat(runtime or tempfile.mkdtemp()), out)
    srv.serve(io.StringIO("".join(json.dumps(m) + "\n" if isinstance(m, dict) else m for m in messages)))
    return [json.loads(line) for line in out.getvalue().splitlines()]


def call(name, args=None, **params):
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": args or {}, **params},
    }


class ProtocolTests(unittest.TestCase):
    def test_handshake_echoes_a_known_version_and_lists_tools(self):
        out = talk(
            FakeHost(),
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "ping"},
        )
        self.assertEqual([m["id"] for m in out], [1, 2, 3])
        self.assertEqual(out[0]["result"]["protocolVersion"], "2025-06-18")
        names = {t["name"] for t in out[1]["result"]["tools"]}
        self.assertEqual(names, {"freefall_task", "freefall_see", "freefall_open", "freefall_web", "freefall_logins"})
        for tool in out[1]["result"]["tools"]:
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_planners_are_told_to_hand_over_check_and_redo(self):
        """a thinking model plans and checks, FreeFall's fast model always does the driving."""
        result = talk(FakeHost(), {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})[0]["result"]
        for word in ("freefall_task", "plan", "check", "again"):
            self.assertIn(word, result["instructions"])

    def test_raw_clicking_is_not_offered_but_can_be_switched_on(self):
        host = FakeHost()
        self.assertTrue(
            talk(host, call("freefall_act", {"actions": [{"action": "key", "keys": "esc"}]}))[0]["result"]["isError"]
        )
        self.assertEqual(host.log, [])
        host.direct_control = True
        out = talk(
            host,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            call("freefall_act", {"actions": [{"action": "wait"}]}),
        )
        self.assertIn("freefall_act", {t["name"] for t in out[0]["result"]["tools"]})
        self.assertFalse(out[1]["result"]["isError"])

    def test_raw_clicks_can_be_named_for_the_safety_gate(self):
        act = next(t for t in ff_mcp.TOOLS if t["name"] == "freefall_act")
        self.assertIn("target", act["inputSchema"]["properties"]["actions"]["items"]["properties"])
        self.assertIn("target", act["description"])

    def test_listing_tools_does_not_start_a_desktop(self):
        host = FakeHost()
        talk(host, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(host.log, [])

    def test_bad_input_gets_errors_not_a_crash(self):
        out = talk(
            FakeHost(), "not json\n", {"jsonrpc": "2.0", "id": 4, "method": "nope"}, call("nope"), call("freefall_task")
        )
        self.assertEqual(out[0]["error"]["code"], -32700)
        self.assertEqual(out[1]["error"]["code"], -32601)
        self.assertTrue(out[2]["result"]["isError"] and out[3]["result"]["isError"])

    def test_web_tool_is_hidden_without_a_web_helper(self):
        host = FakeHost()
        host.web = None
        out = talk(host, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertNotIn("freefall_web", {t["name"] for t in out[0]["result"]["tools"]})


class Pipe:
    """stdin of the server: lines arrive when the client sends them."""

    def __init__(self):
        self.lines = queue.Queue()

    def send(self, msg):
        self.lines.put(json.dumps(msg) + "\n")

    def __iter__(self):
        return iter(self.lines.get, None)


class LongTask(FakeHost):
    def __init__(self):
        super().__init__()
        self.started, self.ended = threading.Event(), None

    def task(self, text, progress, should_stop, hold, inbox=None):
        self.started.set()
        end = time.monotonic() + 10
        while not should_stop() and time.monotonic() < end:
            time.sleep(0.01)
        self.ended = "stopped" if should_stop() else "ran on"
        return {"reply": "Stopped.", "tools": []}


class CancelTests(unittest.TestCase):
    """A planner that changes its mind or goes away must not leave FreeFall working on."""

    def setUp(self):
        self.host, self.pipe, self.out = LongTask(), Pipe(), io.StringIO()
        server = ff_mcp.Server(self.host, ff_mcp.Seat(tempfile.mkdtemp()), self.out)
        self.thread = threading.Thread(target=server.serve, args=(self.pipe,), daemon=True)
        self.thread.start()
        self.pipe.send({**call("freefall_task", {"task": "long"}), "id": 7})
        self.assertTrue(self.host.started.wait(5))

    def sent(self):
        return [json.loads(line) for line in self.out.getvalue().splitlines()]

    def test_other_messages_are_answered_meanwhile_and_cancel_stops_the_task(self):
        self.pipe.send({"jsonrpc": "2.0", "id": 8, "method": "ping"})
        end = time.monotonic() + 5
        while not self.sent() and time.monotonic() < end:
            time.sleep(0.01)
        self.assertEqual([m["id"] for m in self.sent()], [8])
        self.pipe.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 7}})
        self.pipe.send({**call("freefall_see"), "id": 9})
        self.pipe.lines.put(None)
        self.thread.join(5)
        self.assertEqual(self.host.ended, "stopped")
        self.assertEqual([m["id"] for m in self.sent()], [8, 9])  # a cancelled request gets no answer

    def test_the_client_going_away_stops_the_task(self):
        self.pipe.lines.put(None)
        self.thread.join(5)
        self.assertEqual(self.host.ended, "stopped")


class AssistantHostTests(unittest.TestCase):
    def test_a_restarted_desktop_gets_a_new_connection(self):
        host = ff_mcp.AssistantHost()
        started = []
        with (
            mock.patch.object(host.app, "start_desk", lambda: started.append(1)),
            mock.patch("ff_desktop.gio_bus_call", lambda env: None),
            mock.patch.object(host.app, "session_env", lambda: {}),
            mock.patch.object(host.app, "desk_current", lambda: len(started) == 1),
        ):
            host.ready()
            host.ready()
            self.assertEqual(len(started), 1)
            with mock.patch.object(host.app, "desk_current", lambda: False):
                host.ready()
            self.assertEqual(len(started), 2)

    def test_agent_steps_are_in_the_journal(self):
        """an agent's task ran 3 minutes and nothing said what it was doing."""
        host = ff_mcp.AssistantHost()
        wrote = []
        host.app.journal_write = lambda event, data: wrote.append((event, data))
        host.app.app_index = lambda: []
        seen = []

        def run_turn(cfg, history, text, ctx):
            ctx["progress"]({"step": 1, "saw": "a page", "actions": [], "result": "ok"})
            return {"reply": "Done.", "tools": []}

        host.app.run_turn = run_turn
        host.task("x", seen.append, lambda: False, lambda: False)
        self.assertEqual([e for e, _ in wrote], ["user", "step", "assistant"])
        self.assertEqual(wrote[1][1]["saw"], "a page")
        self.assertEqual(seen[0]["step"], 1)

    def test_refreshing_logins_says_when_copying_is_switched_off(self):
        import ff_chrome

        host = ff_mcp.AssistantHost.__new__(ff_mcp.AssistantHost)
        with (
            mock.patch.object(ff_chrome, "may_copy", return_value=False),
            mock.patch.object(ff_chrome, "quit_chrome") as quit_,
        ):
            out = host.logins()
        self.assertFalse(out["ok"])
        self.assertIn("copy_logins", out["error"])
        quit_.assert_not_called()  # nothing to gain: the browser stays open


class ToolTests(unittest.TestCase):
    def test_task_returns_reply_picture_and_progress(self):
        host = FakeHost()
        out = talk(host, call("freefall_task", {"task": "save it"}, _meta={"progressToken": 7}))
        self.assertEqual(out[0]["method"], "notifications/progress")
        self.assertEqual(out[0]["params"]["progressToken"], 7)
        content = out[1]["result"]["content"]
        self.assertIn("Saved.", content[0]["text"])
        self.assertEqual((content[1]["type"], content[1]["mimeType"]), ("image", "image/jpeg"))
        self.assertFalse(out[1]["result"]["isError"])

    def test_failed_task_is_an_error(self):
        host = FakeHost()
        host.task = lambda *a: {"reply": "That did not work: stuck", "tools": [{"name": "computer", "ok": False}]}
        self.assertTrue(talk(host, call("freefall_task", {"task": "x"}))[0]["result"]["isError"])

    def test_act_open_web(self):
        host = FakeHost()
        host.direct_control = True
        talk(
            host,
            call("freefall_act", {"actions": [{"action": "click", "x": 1, "y": 2}]}),
            call("freefall_open", {"what": "Files"}),
            call("freefall_web", {"args": ["open", "https://a.com"]}),
        )
        self.assertEqual(
            [x for x in host.log if x[0] != "ready"],
            [
                ("act", [{"action": "click", "x": 1, "y": 2}]),
                ("open", "Files"),
                ("web", ["open", "https://a.com"]),
                ("web", ["done"]),
            ],
        )  # it leaves: its tabs close
        self.assertTrue(talk(host, call("freefall_open", {"what": "nope"}))[0]["result"]["isError"])

    def test_an_exception_becomes_a_readable_error(self):
        host = FakeHost()
        host.direct_control = True
        host.act = lambda a: (_ for _ in ()).throw(RuntimeError("no screen"))
        out = talk(host, call("freefall_act", {"actions": []}))
        self.assertTrue(out[0]["result"]["isError"])
        self.assertIn("no screen", out[0]["result"]["content"][0]["text"])


class SeatTests(unittest.TestCase):
    """One mouse, one keyboard: one user at a time."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_second_agent_waits_then_gives_up_naming_the_first(self):
        a, b = ff_mcp.Seat(self.dir), ff_mcp.Seat(self.dir)
        with a.take("agent one: book a table"):
            self.assertIn("book a table", ff_mcp.Seat(self.dir).busy()["who"])
            with self.assertRaisesRegex(RuntimeError, "book a table"):
                with b.take("two", wait=0.05):
                    pass
        self.assertIsNone(b.busy())
        with b.take("two", wait=0.05):
            pass

    def test_waits_for_its_turn(self):
        a, b = ff_mcp.Seat(self.dir), ff_mcp.Seat(self.dir)
        order = []

        def first():
            with a.take("one"):
                order.append("one in")
                started.set()
                time.sleep(0.15)
                order.append("one out")

        started = threading.Event()
        t = threading.Thread(target=first)
        t.start()
        started.wait()
        with b.take("two", wait=5):
            order.append("two in")
        t.join()
        self.assertEqual(order, ["one in", "one out", "two in"])

    def test_owner_in_the_picture_pauses_and_stop_stops_the_running_task_only(self):
        s = ff_mcp.Seat(self.dir)
        with s.take("x"):
            self.assertFalse(s.held() or s.stopped())
            s.touch_owner()
            self.assertTrue(s.held())
            os.utime(s.owner_file, (time.time() - 10,) * 2)
            self.assertFalse(s.held())
            s.request_stop()
            self.assertTrue(s.stopped())
        with s.take("y"):
            self.assertFalse(s.stopped())


class CliTests(unittest.TestCase):
    def test_commands(self):
        host, out = FakeHost(), io.StringIO()
        seat = ff_mcp.Seat(tempfile.mkdtemp())
        self.assertEqual(ff_mcp.cli(["do", "save", "it"], host, seat, out), 0)
        self.assertIn(("task", "save it"), host.log)
        self.assertEqual(ff_mcp.cli(["web", "snap"], host, seat, out), 0)
        shot = os.path.join(tempfile.mkdtemp(), "s.jpg")
        self.assertEqual(ff_mcp.cli(["see", shot], host, seat, out), 0)
        self.assertEqual(Path(shot).read_bytes(), b"JPEG")
        self.assertEqual(ff_mcp.cli(["open", "nope"], host, seat, out), 1)
        self.assertEqual(ff_mcp.cli(["bogus"], host, seat, out), 2)


if __name__ == "__main__":
    unittest.main()
