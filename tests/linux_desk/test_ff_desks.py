"""Several agents at once: each gets a desktop of its own and keeps it between its calls."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[2] / "clients/linux-desk"
sys.path.insert(0, str(APP))
import ff_agent  # noqa: E402
import ff_chrome  # noqa: E402
import ff_desks  # noqa: E402
import ff_mcp  # noqa: E402
import ff_vdesk  # noqa: E402
from test_ff_mcp import FakeHost, call  # noqa: E402


class FakeDesk:
    """Which desktops run, without systemd."""

    up: set = set()
    stopped: list = []

    def __init__(self, no=0, **_k):
        self.no = no

    def running(self):
        return self.no in self.up

    def stop(self):
        self.stopped.append(self.no)
        self.up.discard(self.no)


class MovingHost(FakeHost):
    def __init__(self):
        super().__init__()
        self.no = 0

    def use(self, no):
        self.no = no
        self.log.append(("use", no))

    def ready(self):
        super().ready()
        FakeDesk.up.add(self.no)


class DesksCase(unittest.TestCase):
    def setUp(self):
        self.run = tempfile.mkdtemp()
        FakeDesk.up, FakeDesk.stopped = set(), []

    def desks(self, count=2, room=lambda: True, idle=900):
        return ff_desks.Desks(self.run, count=count, idle=idle, desk=FakeDesk, room=room)

    def server(self, desks, host=None):
        return ff_mcp.Server(host or MovingHost(), ff_mcp.Seat(self.run), io.StringIO(), desks=desks)

    @staticmethod
    def ask(server, name, **args):
        return server.answer("tools/call", call(name, args)["params"])["result"]


class LeaseTests(DesksCase):
    def test_each_agent_gets_its_own_and_the_next_one_waits(self):
        d = self.desks()
        a, b = d.take(None, "codex: mail"), d.take(None, "claude: sheets")
        self.assertEqual([1, 2], [a.no, b.no])
        with self.assertRaisesRegex(RuntimeError, "codex: mail.*claude: sheets"):
            d.take(None, "third", wait=0.1)
        a.close()
        self.assertEqual(1, d.take(None, "third", wait=0.1).no)
        b.close()

    def test_a_waiting_agent_starts_as_soon_as_one_is_free(self):
        d = self.desks(count=1)
        first, told = d.take(None, "first"), []
        threading.Timer(0.3, first.close).start()
        began = time.monotonic()
        self.assertEqual(1, d.take(None, "second", wait=5, on_wait=told.append).no)
        self.assertLess(time.monotonic() - began, 2)
        self.assertEqual(["first"], told)

    def test_the_main_desktop_is_never_handed_out_by_itself(self):
        d = self.desks(count=1)
        mine = d.take(None, "a")
        with self.assertRaises(RuntimeError):
            d.take(None, "b", wait=0.1)
        self.assertEqual(0, d.take(0, "b", wait=0.1).no)
        mine.close()

    def test_a_leftover_desktop_is_cleared_for_the_next_agent(self):
        FakeDesk.up = {0, 1}
        self.desks().take(None, "a")
        self.assertEqual([1], FakeDesk.stopped)

    def test_giving_it_back_ends_that_desktop_but_never_the_main_one(self):
        d = self.desks()
        FakeDesk.up = {0}
        own, main = d.take(None, "a"), d.take(0, "b")
        FakeDesk.up.add(own.no)
        own.close(), main.close(), main.close()
        self.assertEqual(([1], {0}), (FakeDesk.stopped, FakeDesk.up))

    def test_no_new_desktop_when_the_computer_is_short_of_memory(self):
        with self.assertRaisesRegex(RuntimeError, "memory"):
            self.desks(room=lambda: False).take(None, "a", wait=0.1)
        self.assertEqual(0, self.desks(room=lambda: False).take(0, "a", wait=0.1).no)

    def test_the_window_sees_who_is_where_and_a_crash_leaves_nobody(self):
        d = self.desks()
        a = d.take(None, "codex")
        a.label("codex: read the mail")
        self.assertEqual([(1, "codex: read the mail")], [(t["no"], t["who"]) for t in d.tenants()])
        a.handle.close()  # the process died: no goodbye
        self.assertEqual([], d.tenants())

    def test_a_lease_survives_nothing_but_its_own_process(self):
        code = (
            f"import sys; sys.path.insert(0, {str(APP)!r}); import ff_desks, time\n"
            f"d = ff_desks.Desks({self.run!r}, count=1, desk=__import__('unittest.mock').mock.MagicMock(), room=lambda: True)\n"
            "lease = d.take(None, 'other process'); print('have it', flush=True); sys.stdin.read()"
        )
        p = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.assertEqual("have it\n", p.stdout.readline())
        with self.assertRaisesRegex(RuntimeError, "other process"):
            self.desks(count=1).take(None, "me", wait=0.1)
        p.kill()
        p.wait()
        p.stdin.close(), p.stdout.close()
        self.assertEqual(1, self.desks(count=1).take(None, "me", wait=2).no)


class ServerTests(DesksCase):
    def test_two_agents_never_share_and_keep_theirs_between_calls(self):
        d = self.desks()
        one, two = self.server(d), self.server(d)
        for _ in range(2):
            self.ask(one, "freefall_task", task="write a letter")
            self.ask(two, "freefall_task", task="sort my files")
        self.assertEqual([[1], [2]], [[x[1] for x in s.host.log if x[0] == "use"] for s in (one, two)])
        self.assertEqual(
            {1: "an agent: write a letter", 2: "an agent: sort my files"}, {t["no"]: t["who"] for t in d.tenants()}
        )

    def test_listing_tools_takes_no_desktop(self):
        s = self.server(d := self.desks())
        s.answer("initialize", {"clientInfo": {"name": "codex"}})
        s.answer("tools/list", {})
        self.assertEqual([], d.tenants())
        self.ask(s, "freefall_see")
        self.assertIn("codex", d.tenants()[0]["who"])

    def test_an_agent_that_goes_away_gives_it_back(self):
        d = self.desks()
        s = self.server(d)
        s.serve(io.StringIO(json.dumps(call("freefall_see")) + "\n"))
        self.assertEqual(([], [1]), (d.tenants(), FakeDesk.stopped))

    def test_it_can_move_to_the_main_desktop_and_hand_back(self):
        d = self.desks()
        s = self.server(d)
        self.ask(s, "freefall_see")
        self.ask(s, "freefall_desk", use="main")
        self.assertEqual((0, [0], [1]), (s.host.no, [t["no"] for t in d.tenants()], FakeDesk.stopped))
        other = self.server(d)
        with mock.patch.object(ff_desks, "WAIT", 0.1):
            refused = self.ask(other, "freefall_desk", use="main")
        self.assertTrue(refused["isError"])
        self.ask(s, "freefall_desk", use="done")
        self.assertEqual([], d.tenants())
        self.assertFalse(self.ask(other, "freefall_desk", use="main")["isError"])
        self.assertTrue(self.ask(other, "freefall_desk", use="mars")["isError"])

    def test_an_unused_desktop_is_given_back_and_the_agent_is_told(self):
        d = self.desks(idle=0.05)
        s = self.server(d)
        self.ask(s, "freefall_see")
        s.lease.used -= 1
        s.let_go_if_idle()
        self.assertEqual([], d.tenants())
        self.assertIn("new, empty desktop", self.ask(s, "freefall_see")["content"][0]["text"])
        self.assertNotIn("new, empty desktop", self.ask(s, "freefall_see")["content"][0]["text"])

    def test_the_command_line_stays_on_the_main_desktop_and_takes_turns(self):
        d, out, host = self.desks(), io.StringIO(), MovingHost()
        self.assertEqual(0, ff_mcp.cli(["do", "x"], host, ff_mcp.Seat(self.run), out, desks=d))
        self.assertEqual(([], []), (d.tenants(), FakeDesk.stopped))
        agent = d.take(0, "codex: gmail")
        with mock.patch.object(ff_desks, "WAIT", 0.1):
            self.assertEqual(1, ff_mcp.cli(["do", "x"], host, ff_mcp.Seat(self.run), out, desks=d))
        self.assertIn("codex: gmail", out.getvalue())
        agent.close()


class PlaceTests(unittest.TestCase):
    """Nothing of one desktop may be shared with another: bus, screen socket, unit, browser."""

    def test_names(self):
        main, two = ff_vdesk.VirtualDesk(runtime="/r"), ff_vdesk.VirtualDesk(runtime="/r", no=2)
        self.assertEqual(("freefall-desktop.service", "/r/freefall-desk/env"), (main.unit, str(main.env_file)))
        self.assertEqual(("freefall-desktop@" + "2.service", "/r/freefall-desk-2/env"), (two.unit, str(two.env_file)))
        for run in ("/r", "/r/freefall-desk", "/r/freefall-desk-2"):
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": run}):
                self.assertEqual("/r", ff_vdesk.runtime_dir())

    def test_each_desktop_has_its_own_chrome(self):
        self.assertEqual((ff_chrome.OWN, ff_chrome.PORT), ff_chrome.place(0))
        self.assertEqual(("freefall-chrome-2", ff_chrome.PORT + 2), (ff_chrome.place(2)[0].name, ff_chrome.place(2)[1]))
        argv, env = ff_chrome.command(
            [],
            {
                "FREEFALL_DESK": "1",
                "FREEFALL_DESK_NO": "2",
                "XDG_RUNTIME_DIR": "/r/freefall-desk-2",
                "WAYLAND_DISPLAY": "wayland-72",
            },
            *ff_chrome.place(2),
        )
        self.assertEqual(
            ("/r", "wayland-72", "unix:path=/r/bus"),
            (env["XDG_RUNTIME_DIR"], env["WAYLAND_DISPLAY"], env["DBUS_SESSION_BUS_ADDRESS"]),
        )
        self.assertTrue(any(a.endswith("/freefall-chrome-2") for a in argv))

    def test_an_app_on_another_desktop_is_not_seen_or_closed(self):
        from test_assistant_actions import ffa

        two = b"A=1\0FREEFALL_DESK=1\0FREEFALL_DESK_NO=2\0"
        main = b"A=1\0FREEFALL_DESK=1\0"
        self.assertEqual(
            [True, False, False, True],
            [ffa.on_desk(two, 2), ffa.on_desk(two, 0), ffa.on_desk(main, 2), ffa.on_desk(main, 0)],
        )

    def test_the_launcher_keeps_desktops_apart_and_ends_one_nobody_holds(self):
        sh = (APP / "share/desktop/freefall-desktop").read_text()
        self.assertEqual(
            0, subprocess.run(["bash", "-n", str(APP / "share/desktop/freefall-desktop")], check=False).returncode
        )
        self.assertNotRegex(sh, r"wayland-7(?!\$\{TAG)\b")  # only where SCREEN is made
        self.assertIn("flock -n", sh)
        unit = (APP / "share/systemd/freefall-desktop@.service").read_text()
        self.assertIn("Environment=FREEFALL_DESK_NO=%i", unit)
        self.assertIn("MemoryMax=", unit)


class WatchTests(DesksCase):
    """The owner looks through all desktops in the user's window, and can help any agent."""

    def test_the_counter_and_the_arrows(self):
        rows = [{"no": 3, "who": "c"}, {"no": 1, "who": "a"}, {"no": 0, "who": "m"}]
        self.assertEqual([0, 1, 3], ff_desks.views(rows))
        self.assertEqual([0], ff_desks.views([]))
        self.assertEqual(
            [1, 3, 0, 3], [ff_desks.turn([0, 1, 3], now, by) for now, by in ((0, 1), (1, 1), (3, 1), (0, -1))]
        )
        self.assertEqual(0, ff_desks.turn([0, 1], 3, 1))  # the one the user looked at is gone

    def test_what_he_types_reaches_the_agent_at_work_there(self):
        run = tempfile.mkdtemp()
        window, agent, heard = ff_mcp.Seat(run, 2), ff_mcp.Seat(run, 2), []
        window.inbox().put("from yesterday")
        with agent.take("bravo: a poem"):
            inbox = agent.inbox()
            self.assertFalse(inbox.pending())
            window.inbox().put("call it blue.txt")
            window.inbox().put("and make it short")
            self.assertTrue(inbox.pending())
            heard = inbox.take()
            self.assertEqual([], inbox.take())
        self.assertEqual(["call it blue.txt", "and make it short"], heard)

    def test_the_calling_agent_is_told_what_he_said(self):
        class Host(MovingHost):
            def task(self, text, progress, should_stop, hold, inbox=None):
                ff_mcp.Seat(run, self.no).inbox().put("make it blue")
                return {"reply": f"Saved {inbox.take()}", "tools": []}

        run = tempfile.mkdtemp()
        srv = ff_mcp.Server(
            Host(), ff_mcp.Seat(run), io.StringIO(), desks=ff_desks.Desks(run, 2, desk=FakeDesk, room=lambda: True)
        )
        out = json.dumps(srv.answer("tools/call", {"name": "freefall_task", "arguments": {"task": "draw"}}))
        self.assertIn("The owner said to FreeFall meanwhile: make it blue", out)

    def test_database_names_have_no_dash(self):
        self.assertIn(
            "UseLocking", (APP / "share/desktop/freefall-desktop").read_text()
        )  # or no saving in the home folder
        self.assertIn("freefall${TAG/-/_}", (APP / "share/desktop/freefall-desktop").read_text())


class SavedTests(unittest.TestCase):
    def test_a_file_another_agent_wrote_is_not_taken_for_ours(self):
        agent = ff_agent.Agent.__new__(ff_agent.Agent)
        agent.task, agent.call = "save it as poem.txt", lambda _m: [{"title": "notes.odt - Writer"}]
        with mock.patch.object(
            ff_agent, "changed_files", lambda *_a, **_k: ["~/other.txt", "~/poem.txt", "~/notes.odt"]
        ):
            agent.alone = lambda: True
            self.assertEqual(3, len(agent.wrote(0)))
            agent.alone = lambda: False
            self.assertEqual(["~/poem.txt", "~/notes.odt"], agent.wrote(0))


if __name__ == "__main__":
    unittest.main()
