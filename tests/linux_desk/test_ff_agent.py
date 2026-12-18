"""ff_agent: the see -> decide -> act loop that drives ANY app ."""

from __future__ import annotations

import functools
import io
import json
import sys
import os
import tempfile
import time
import unittest
from unittest import mock
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "clients/linux-desk"))

from PIL import Image  # noqa: E402

import ff_agent  # noqa: E402
import ff_desktop  # noqa: E402
import ff_llm  # noqa: E402


@functools.lru_cache(maxsize=None)
def png(color="white", size=(1920, 1080)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def setUpModule():
    """An empty home: the agent lists what changed there before every decision."""
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    env = mock.patch.dict(os.environ, {"HOME": tmp.name})
    env.start()
    unittest.addModuleCleanup(env.stop)


class FakeDesktop:
    """Records actions; each action can repaint the 'screen' so change detection has something to see."""

    def __init__(self, frames=None, windows=None, idle=None):
        self.frames = list(frames or [png()])
        self.calls: list[tuple] = []
        self.wins = (
            windows
            if windows is not None
            else [
                {
                    "id": "1",
                    "title": "Untitled",
                    "app_name": "Text Editor",
                    "wm_class": "gnome-text-editor",
                    "focus": True,
                }
            ]
        )
        self.idle = idle  # None = mirror our own last action (no user input)
        self.clock = 0.0

    def call(self, method, *args):
        self.calls.append((method, *args))
        if method == "Geometry":
            return {"width": 1920, "height": 1080, "scale": 1.0}
        if method == "Screenshot":
            data = self.frames[0] if len(self.frames) == 1 else self.frames.pop(0)
            Path(args[0]).write_bytes(data)
            return True
        if method == "List":
            return self.wins
        if method == "UserIdle":
            return 10**9 if self.idle is None else self.idle
        return True


def scripted(*replies):
    """A chat() that returns the given model replies in order and keeps what it was shown."""
    seen = []

    def chat(messages, **kw):
        seen.append(messages)
        chat.kw.append(kw)
        return (
            json.dumps(replies[len(seen) - 1])
            if not isinstance(replies[len(seen) - 1], str)
            else replies[len(seen) - 1]
        )

    chat.seen = seen
    chat.kw = []
    return chat


def agent(desk, chat, **kw):
    kw.setdefault("settle_max", 0.0)
    kw.setdefault("verify", False)
    kw.setdefault("open_wait", 0.0)
    kw.setdefault("refine", False)
    kw.setdefault("late", 0.0)
    return ff_agent.Agent(call=desk.call, chat=chat, sleep=lambda s: None, **kw)


class BatchPaceTests(unittest.TestCase):
    def test_typing_waits_for_what_the_last_key_or_click_opens(self):
        """ctrl+n then typing in one batch put the first word into the old window."""
        slept, desk = [], FakeDesktop()
        a = ff_agent.Agent(call=desk.call, chat=None, sleep=slept.append, clock=lambda: 5.0, refine=False)
        f = a.grab()
        a.act(f, {"action": "type", "text": "a"})
        self.assertEqual(slept, [])
        a.act(f, {"action": "key", "keys": "ctrl+n"})
        a.act(f, {"action": "type", "text": "b"})
        self.assertEqual([round(x, 6) for x in slept], [ff_agent.KEY_PAUSE])
        a.act(f, {"action": "key", "keys": "enter"})
        self.assertEqual(
            [round(x, 6) for x in slept], [ff_agent.KEY_PAUSE]
        )  # after plain typing there is nothing to wait for


class StuckHelpTests(unittest.TestCase):
    """4/8 stuck, mostly re-clicking "Home" in a save dialog that already was in the home folder."""

    def test_model_is_told_which_folder_is_home(self):
        chat = scripted({"screen": "s", "actions": [{"action": "done", "summary": "x"}]})
        with unittest.mock.patch.dict("os.environ", {"HOME": "/srv/zed"}):
            agent(FakeDesktop(), chat).run("t")
        text = chat.seen[0][1]["content"][0]["text"]
        self.assertIn("/srv/zed", text)
        self.assertIn('"zed"', text)

    def test_thinks_only_once_stuck(self):
        acts = [{"screen": "s", "actions": [{"action": "click", "x": x, "y": 300}]} for x in (100, 300, 500)]
        chat = scripted(*acts, {"screen": "s", "actions": [{"action": "done", "summary": "x"}]})
        agent(FakeDesktop(), chat).run("t")
        self.assertEqual([bool(k.get("think")) for k in chat.kw], [False, False, True, True])


class ParseTests(unittest.TestCase):
    def test_json_with_chatter_and_fences(self):
        self.assertEqual(
            [{"action": "click", "x": 5, "y": 6}],
            ff_agent.parse_actions('sure:\n```json\n{"action":"click","x":5,"y":6}\n```'),
        )

    def test_batch(self):
        out = ff_agent.parse_actions('{"actions":[{"action":"click","x":1,"y":2},{"action":"type","text":"hi"}]}')
        self.assertEqual(["click", "type"], [a["action"] for a in out])

    def test_batch_is_capped(self):
        many = {"actions": [{"action": "key", "keys": "tab"}] * 20}
        self.assertEqual(ff_agent.MAX_BATCH, len(ff_agent.parse_actions(json.dumps(many))))

    def test_garbage_raises(self):
        with self.assertRaises(ValueError):
            ff_agent.parse_actions("I will click the button")
        with self.assertRaises(ValueError):
            ff_agent.parse_actions('{"action":"teleport"}')


class LoopTests(unittest.TestCase):
    def test_click_is_scaled_from_frame_to_screen(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        chat = scripted({"action": "click", "x": 640, "y": 360}, {"action": "done", "summary": "clicked"})
        out = agent(desk, chat).run("click the middle")
        self.assertTrue(out["ok"], out)
        click = next(c for c in desk.calls if c[0] == "Click")
        self.assertEqual(("Click", 960.0, 540.0, 1, 1), click)  # 1280-wide frame -> 1920 screen

    def test_model_sees_a_downscaled_image_and_the_task(self):
        desk = FakeDesktop()
        chat = scripted({"action": "done", "summary": "nothing to do"})
        agent(desk, chat).run("open the menu")
        user = chat.seen[0][-1]["content"]
        text = " ".join(p.get("text", "") for p in user if p["type"] == "text")
        self.assertIn("open the menu", text)
        self.assertIn("1280x720", text)
        self.assertIn("Text Editor", text)
        img = next(p for p in user if p["type"] == "image_url")
        self.assertTrue(img["image_url"]["url"].startswith("data:image/"))

    def test_type_key_scroll_drag_open_route_to_desktop(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        opened = []
        chat = scripted(
            {
                "actions": [
                    {"action": "type", "text": "hello\n"},
                    {"action": "key", "keys": "ctrl+s"},
                    {"action": "scroll", "x": 100, "y": 100, "amount": -3},
                    {"action": "drag", "x1": 0, "y1": 0, "x2": 640, "y2": 360},
                    {"action": "open", "app": "drawing"},
                ]
            },
            {"action": "done", "summary": "ok"},
        )
        out = agent(desk, chat, open_app=lambda name: opened.append(name) or {"ok": True}).run("t")
        self.assertTrue(out["ok"], out)
        names = [c[0] for c in desk.calls]
        self.assertIn(("TypeText", "hello\n"), desk.calls)
        self.assertIn(("Keys", [0xFFE3, ord("s")]), desk.calls)
        self.assertIn(("Scroll", 150.0, 150.0, -3), desk.calls)
        self.assertIn(("Drag", 0.0, 0.0, 960.0, 540.0), desk.calls)
        self.assertEqual(["drawing"], opened)
        self.assertLess(names.index("TypeText"), names.index("Keys"))

    def test_draw_follows_every_point_in_one_stroke(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        chat = scripted({"action": "draw", "points": [0, 0, 640, 0, 640, 360]}, {"action": "done", "summary": "ok"})
        agent(desk, chat).run("draw a corner")
        self.assertIn(("Path", [(0.0, 0.0), (960.0, 0.0), (960.0, 540.0)]), desk.calls)

    def test_a_curve_is_round_and_passes_through_its_points(self):
        ring = [(100, 50), (135, 65), (150, 100), (135, 135), (100, 150), (65, 135), (50, 100), (65, 65), (100, 50)]
        path = ff_agent.smooth(ring)
        for point in ring:
            self.assertIn(point, path)
        far = [abs(((x - 100) ** 2 + (y - 100) ** 2) ** 0.5 - 50) for x, y in path]
        self.assertLess(max(far), 1.5, "eight points of a circle must give a circle")
        self.assertEqual(ff_agent.smooth([(0, 0), (9, 9)]), [(0, 0), (9, 9)])

    def test_bad_points_are_told_not_drawn(self):
        for points in (None, [1, 2], [1, 2, 3], [1, 2, "x", 4], [10, 10, 5000, 10]):
            desk = FakeDesktop(frames=[png("white")])
            chat = scripted({"action": "draw", "points": points}, {"action": "done", "summary": "ok"})
            agent(desk, chat).run("t")
            self.assertNotIn("Path", [c[0] for c in desk.calls], points)
            self.assertIn("ERROR", chat.seen[1][-1]["content"][0]["text"])

    def test_done_ask_fail_statuses(self):
        for reply, status, ok in (
            ({"action": "done", "summary": "s"}, "done", True),
            ({"action": "ask", "question": "Send the email to Bob?"}, "ask", False),
            ({"action": "fail", "reason": "no such button"}, "fail", False),
        ):
            out = agent(FakeDesktop(), scripted(reply)).run("t")
            self.assertEqual(status, out["status"])
            self.assertEqual(ok, out["ok"])
        ask = agent(FakeDesktop(), scripted({"action": "ask", "question": "Send it?"})).run("t")
        self.assertTrue(ask["needs_confirmation"])
        self.assertIn("Send it?", ask["summary"])

    def test_no_change_is_reported_back_to_the_model(self):
        desk = FakeDesktop(frames=[png("white")])  # screen never changes
        chat = scripted({"action": "click", "x": 10, "y": 10}, {"action": "done", "summary": "x"})
        agent(desk, chat).run("t")
        second = " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")
        self.assertIn("screen did not change", second)

    def test_stuck_loop_fails_instead_of_spinning(self):
        desk = FakeDesktop(frames=[png("white")])
        chat = scripted(*([{"action": "click", "x": 10, "y": 10}] * 40))
        out = agent(desk, chat).run("t")
        self.assertFalse(out["ok"])
        self.assertEqual("stuck", out["status"])
        self.assertLessEqual(out["steps"], 8)

    def test_step_cap(self):
        frames = [png(c) for c in ("white", "gray", "black") * 30]
        desk = FakeDesktop(frames=frames)
        chat = scripted(*([{"action": "click", "x": 10, "y": 10}, {"action": "click", "x": 20, "y": 20}] * 40))
        out = agent(desk, chat, max_steps=5).run("t")
        self.assertEqual("step_limit", out["status"])
        self.assertEqual(5, out["steps"])

    def test_user_input_takes_over(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")], idle=5)  # someone touched the mouse 5 ms ago
        chat = scripted({"action": "click", "x": 10, "y": 10}, {"action": "click", "x": 10, "y": 10})
        tick = iter(range(10**6))
        out = agent(desk, chat, clock=lambda: float(next(tick))).run("t")  # 1 s passes per clock read
        self.assertEqual("stopped", out["status"])
        self.assertIn("you took over", out["summary"])

    def test_never_types_into_a_terminal(self):
        desk = FakeDesktop(
            windows=[{"id": "1", "title": "user@host: ~", "app_name": "Terminal", "wm_class": "ptyxis", "focus": True}]
        )
        chat = scripted({"action": "type", "text": "rm -rf ~\n"}, {"action": "fail", "reason": "gave up"})
        agent(desk, chat).run("t")
        self.assertFalse(any(c[0] in ("TypeText", "Keys") for c in desk.calls))
        second = " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")
        self.assertIn("terminal", second.lower())

    def test_blocked_keys_never_sent(self):
        desk = FakeDesktop()
        chat = scripted({"action": "key", "keys": "super+l"}, {"action": "fail", "reason": "x"})
        agent(desk, chat).run("t")
        self.assertFalse(any(c[0] == "Keys" for c in desk.calls))

    def test_bad_model_output_is_retried_then_fails(self):
        out = agent(FakeDesktop(), scripted("hmm", "still prose", "nope")).run("t")
        self.assertFalse(out["ok"])
        self.assertEqual("model_error", out["status"])

    def test_out_of_frame_click_rejected(self):
        desk = FakeDesktop()
        chat = scripted({"action": "click", "x": 5000, "y": 10}, {"action": "fail", "reason": "x"})
        agent(desk, chat).run("t")
        self.assertFalse(any(c[0] == "Click" for c in desk.calls))

    def test_unavailable_desktop_is_a_clear_error(self):
        def call(method, *a):
            raise ff_desktop.DesktopError("window control is not active yet (log out and back in once)")

        out = ff_agent.Agent(call=call, chat=scripted(), sleep=lambda s: None).run("t")
        self.assertFalse(out["ok"])
        self.assertIn("log out and back in", out["summary"])


class SettleTests(unittest.TestCase):
    def test_waits_for_screen_to_stop_changing(self):
        desk = FakeDesktop(frames=[png("white"), png("gray"), png("black"), png("black"), png("black")])
        clock = [0.0]

        def sleep(s):
            clock[0] += s

        a = ff_agent.Agent(call=desk.call, chat=scripted(), sleep=sleep, clock=lambda: clock[0], settle_max=2.0)
        frame = a.settle(a.grab())
        self.assertEqual(frame.digest, ff_agent._thumb(Image.open(io.BytesIO(png("black")))))


class AccuracyTests(unittest.TestCase):
    def test_done_is_checked_and_rejected_when_screen_disagrees(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        chat = scripted(
            {"action": "done", "summary": "replaced, now saving"},
            {"complete": False, "missing": "the file is not saved (title shows *)"},
            {"action": "key", "keys": "ctrl+s"},
            {"action": "done", "summary": "saved"},
            {"complete": True, "missing": ""},
        )
        out = agent(desk, chat, verify=True).run("replace and save")
        self.assertTrue(out["ok"], out)
        self.assertIn(("Keys", [0xFFE3, ord("s")]), desk.calls)
        third = " ".join(p.get("text", "") for p in chat.seen[2][-1]["content"] if p["type"] == "text")
        self.assertIn("not saved", third)
        verify = " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")
        self.assertIn("replace and save", verify)

    def test_verifier_garbage_counts_as_not_verified_then_accepts_on_retry(self):
        desk = FakeDesktop()
        chat = scripted(
            {"action": "done", "summary": "a"}, "???", {"action": "done", "summary": "b"}, {"complete": True}
        )
        out = agent(desk, chat, verify=True).run("t")
        self.assertTrue(out["ok"], out)

    def test_open_of_an_app_that_is_already_there_does_not_wait_or_fail(self):
        """A single-instance app makes no second window: 12 s lost and an error, though it was right in front."""
        desk, now = FakeDesktop(), [0.0]
        a = ff_agent.Agent(
            call=desk.call,
            chat=None,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            clock=lambda: now[0],
            open_app=lambda n: {"ok": True},
            refine=False,
        )
        self.assertIn("already open", a.act(a.grab(), {"action": "open", "app": "text editor"}))
        self.assertLess(now[0], 4)

    def test_open_of_a_page_in_a_running_browser_is_seen_by_its_title(self):
        desk, now = (
            FakeDesktop(
                windows=[{"id": "1", "title": "Old page", "app_name": "Chrome", "wm_class": "chrome", "focus": True}]
            ),
            [0.0],
        )

        def wait(s):
            now[0] += s
            if now[0] > 1:
                desk.wins = [{**desk.wins[0], "title": "Shop"}]

        a = ff_agent.Agent(
            call=desk.call, chat=None, sleep=wait, clock=lambda: now[0], open_app=lambda n: {"ok": True}, refine=False
        )
        self.assertIn("Shop", a.act(a.grab(), {"action": "open", "app": "http://shop.test/"}))
        self.assertLess(now[0], 3)

    def test_a_step_tells_how_long_it_thought(self):
        seen = []
        chat = scripted({"action": "key", "keys": "tab"}, {"action": "done", "summary": "x"})
        agent(FakeDesktop(), chat, on_step=seen.append).run("t")
        self.assertGreaterEqual(seen[0]["thought_s"], 0)

    def test_open_waits_for_a_window_and_reports_it(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")], windows=[])

        def open_app(name):
            desk.wins = [{"id": "9", "title": "Calculator", "app_name": "Calculator", "focus": True}]
            return {"ok": True}

        chat = scripted({"action": "open", "app": "calculator"}, {"action": "fail", "reason": "x"})
        agent(desk, chat, open_app=open_app).run("t")
        second = " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")
        self.assertIn("window appeared: Calculator", second)

    def test_open_without_window_is_an_error(self):
        desk = FakeDesktop(windows=[])
        chat = scripted({"action": "open", "app": "nothing"}, {"action": "fail", "reason": "x"})
        agent(desk, chat, open_app=lambda n: {"ok": True}, open_wait=0.0).run("t")
        second = " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")
        self.assertIn("no new window", second)


class SlowScreenTests(unittest.TestCase):
    """a benchmark run: a page that loaded 3 s later was never seen; five blocked steps in a row on the old picture."""

    def test_a_late_change_is_waited_for(self):
        desk, now = FakeDesktop(frames=[png("white")]), [0.0]

        def sleep(s):
            now[0] += s
            if now[0] > 1.5:
                desk.frames = [png("black")]

        chat = scripted({"action": "key", "keys": "enter"}, {"action": "done", "summary": "x"})
        ff_agent.Agent(
            call=desk.call, chat=chat, sleep=sleep, clock=lambda: now[0], settle_max=0.3, verify=False, refine=False
        ).run("t")
        self.assertIn("the screen changed", chat.seen[1][-1]["content"][0]["text"])

    def test_a_blocked_repeat_looks_at_the_screen_again(self):
        desk = FakeDesktop(frames=[png("white")])
        click = {"action": "click", "target": "Go", "x": 10, "y": 10}
        chat = scripted(click, click, click, click, {"action": "done", "summary": "x"})
        answer = lambda m, **kw: (len(chat.seen) == 2 and setattr(desk, "frames", [png("black")])) or chat(m, **kw)  # noqa: E731
        out = agent(desk, answer).run("t")
        self.assertTrue(out["ok"], out)
        self.assertEqual(3, len([c for c in desk.calls if c[0] == "Click"]), "on the new screen the click counts again")


class ClosingDialogTests(unittest.TestCase):
    """A save dialog stands still for 0.5 s after Enter and then closes. The picture taken before that
    made the model press Save again, on whatever was there by then."""

    def look_after(self, act):
        desk, now, done = FakeDesktop(frames=[png("white")]), [0.0], []

        def call(method, *args):
            if method in ("TypeText", "Keys", "Click"):
                done.append(now[0])
            if done and now[0] >= done[0] + 0.55:
                desk.frames = [png("black")]
            elif done:
                desk.frames = [png("gray")]
            return desk.call(method, *args)

        a = ff_agent.Agent(
            call=call,
            chat=scripted(act, {"action": "done", "summary": "x"}),
            clock=lambda: now[0],
            verify=False,
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            refine=False,
        )
        looks, settle = [], a.settle
        a.settle = lambda f: looks.append(settle(f)) or looks[-1]
        a.run("t")
        return looks[0].digest == ff_agent.Agent(call=FakeDesktop([png("black")]).call, chat=None).grab().digest, now[0]

    def test_after_enter_or_a_click_the_closing_dialog_is_waited_for(self):
        for act in (
            {"action": "type", "text": "/home/a/b.txt\n"},
            {"action": "key", "keys": "enter"},
            {"action": "click", "target": "Save", "x": 5, "y": 5},
        ):
            self.assertTrue(self.look_after(act)[0], act)

    def test_plain_typing_does_not_wait(self):
        self.assertLess(self.look_after({"action": "type", "text": "abc"})[1], 0.6)


class ShortWayTests(unittest.TestCase):
    """Steps a benchmark run wasted."""

    TXT = {"id": "1", "title": "a.txt", "app_name": "Text Editor", "wm_class": "gnome-text-editor", "focus": False}
    FOX = {"id": "2", "title": "Shop", "app_name": "Firefox", "wm_class": "firefox", "focus": True}

    def text(self, desk):
        chat = scripted({"action": "done", "summary": "x"})
        agent(desk, chat).run("t")
        return chat.seen[0][-1]["content"][0]["text"]

    def test_open_brings_a_window_behind_another_to_the_front(self):
        desk, now = FakeDesktop(windows=[dict(self.TXT), dict(self.FOX)]), [0.0]

        def call(method, *args):
            if method == "Activate":
                for w in desk.wins:
                    w["focus"] = w["id"] == args[0]
            return desk.call(method, *args)

        a = ff_agent.Agent(
            call=call,
            chat=None,
            clock=lambda: now[0],
            sleep=lambda s: now.__setitem__(0, now[0] + s),
            open_app=lambda n: {"ok": True},
            open_wait=12.0,
        )
        self.assertIn("Text Editor", a.act(a.grab(), {"action": "open", "app": "Text Editor"}))
        self.assertIn(("Activate", "1"), desk.calls)
        self.assertLess(now[0], 3.0)

    def test_a_dialog_in_front_brings_the_one_step_way_to_save(self):
        with mock.patch.dict(os.environ, {"HOME": "/srv/zed"}):
            self.assertIn('"/srv/zed/Documents/', self.text(FakeDesktop(windows=[dict(self.TXT)])))
            self.assertNotIn("dialog has the keyboard", self.text(FakeDesktop(windows=[dict(self.FOX)])))
            self.assertNotIn("dialog has the keyboard", self.text(FakeDesktop(windows=[])))
            self.assertNotIn(
                "dialog has the keyboard", self.text(FakeDesktop(windows=[dict(self.TXT, minimized=True)]))
            )

    def test_a_terminal_is_only_opened_when_the_task_wants_one(self):
        opened = []
        a = agent(FakeDesktop(), None, open_app=lambda n: opened.append(n) or {"ok": True})
        a.task = "add up the amounts in expenses.txt"
        with self.assertRaisesRegex(ff_agent.AgentError, "full path"):
            a.act(a.grab(), {"action": "open", "app": "gnome-terminal"})
        self.assertEqual(opened, [])
        a.task = "open the terminal"
        with self.assertRaisesRegex(ff_agent.AgentError, "no new window"):
            a.act(a.grab(), {"action": "open", "app": "gnome-terminal"})
        self.assertEqual(opened, ["gnome-terminal"])

    def test_the_paint_apps_shape_menu_is_refused_once(self):
        desk = FakeDesktop(
            windows=[
                {
                    "id": "3",
                    "title": "Unsaved file",
                    "app_name": "Drawing",
                    "focus": True,
                    "wm_class": "com.github.maoschanz.drawing",
                }
            ]
        )
        a = agent(desk, None)
        menu = {"action": "click", "target": "Shape options dropdown", "x": 373, "y": 697}
        with self.assertRaisesRegex(ff_agent.AgentError, "already set"):
            a.act(a.grab(), menu)
        a.act(a.grab(), menu)  # insisting is allowed: the task may really want another shape
        self.assertEqual(1, len([c for c in desk.calls if c[0] == "Click"]))


class HeldKeyTests(unittest.TestCase):
    def test_ctrl_and_shift_clicks(self):
        desk = FakeDesktop()
        a = agent(desk, None)
        a.act(a.grab(), {"action": "click", "target": "b.pdf", "x": 640, "y": 360, "hold": "ctrl+shift"})
        self.assertIn(("ClickHolding", 960.0, 540.0, 1, 1, [0xFFE3, 0xFFE1]), desk.calls)
        for bad in ("super", "a", "ctrl+alt+delete"):
            with self.assertRaises(ff_agent.AgentError):
                a.act(a.grab(), {"action": "click", "target": "b", "x": 1, "y": 1, "hold": bad})


class CheckKnowsWhatWasDoneTests(unittest.TestCase):
    def test_the_final_check_sees_the_windows_and_the_last_steps(self):
        chat = scripted(
            {"action": "key", "keys": "ctrl+s"},
            {"action": "done", "summary": "saved"},
            {"complete": True, "missing": ""},
        )
        agent(FakeDesktop(), chat, verify=True).run("save it")
        shown = chat.seen[2][0]["content"][0]["text"]
        self.assertIn("ctrl+s", shown)
        self.assertIn("Text Editor: Untitled", shown)


class FilesOnDiskTests(unittest.TestCase):
    """a benchmark run: it read "notes-2026.txt.txt" off the screen and spent 20 steps on a file that was right."""

    def test_only_what_changed_since_the_start_newest_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "Documents/deep").mkdir(parents=True)
            (home / ".cache").mkdir()
            (home / "old.txt").write_text("x")
            time.sleep(0.05)
            since = time.time()
            time.sleep(0.05)
            (home / "Documents/notes.txt").write_text("x")
            (home / ".cache/noise").write_text("x")
            time.sleep(0.05)
            (home / "old.txt").rename(home / "Documents/deep/new name.txt")
            self.assertEqual(
                ff_agent.changed_files(since, home), ["~/Documents/deep/new name.txt", "~/Documents/notes.txt"]
            )
            self.assertEqual(ff_agent.changed_files(time.time() + 1, home), [])

    def test_a_huge_home_costs_next_to_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            for n in range(40):
                (Path(tmp) / f"d{n}").mkdir()
                for m in range(200):
                    (Path(tmp) / f"d{n}/f{m}").touch()
            began = time.perf_counter()
            ff_agent.changed_files(0, Path(tmp))
            self.assertLess(time.perf_counter() - began, 0.3)

    def test_the_model_and_the_final_check_both_see_them(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": tmp}):
            desk = FakeDesktop()
            chat = scripted(
                {"action": "key", "keys": "ctrl+s"},
                {"action": "done", "summary": "saved"},
                {"complete": True, "missing": ""},
            )
            agent(desk, lambda m, **kw: ((Path(tmp) / "list.txt").write_text("x"), chat(m, **kw))[1], verify=True).run(
                "save it as list.txt"
            )
            for shown in (chat.seen[1][-1]["content"][0]["text"], chat.seen[2][0]["content"][0]["text"]):
                self.assertIn("~/list.txt", shown)


class ActionShapeTests(unittest.TestCase):
    """a benchmark run: the label of a click landed in "summary" or "reason", so nobody looked twice and it missed."""

    def shapes(self):
        return {
            kind: shape
            for shape in ff_agent.STEP_SCHEMA["properties"]["actions"]["items"]["anyOf"]
            for kind in shape["properties"]["action"]["enum"]
        }

    def test_every_action_has_one_shape_with_all_it_needs(self):
        shapes = self.shapes()
        self.assertEqual(set(shapes), ff_agent.ACTIONS)
        for kind in ff_agent.CLICKS:
            self.assertEqual(shapes[kind]["required"], ["action", "target", "x", "y"])
        for shape in shapes.values():
            self.assertFalse(shape["additionalProperties"])
            self.assertLessEqual(set(shape["required"]), set(shape["properties"]))

    def test_a_label_in_the_wrong_field_is_still_looked_up(self):
        chat = scripted({"found": True, "x": 100, "y": 100})
        a = agent(FakeDesktop(), chat, refine=True)
        a.act(a.grab(), {"action": "click", "x": 100, "y": 100, "summary": "Documents folder"})
        self.assertIn("Documents folder", chat.seen[0][0]["content"][0]["text"])


class GroundingTests(unittest.TestCase):
    def test_click_with_target_is_refined_on_a_zoomed_crop(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        # frame 1280x720 -> click (500, 616) = full (750, 924); crop 640x360 around it -> x0=430, y0=720
        # refine says (420, 260) in the 2x crop -> full (430+210, 720+130) = (640, 850)
        chat = scripted(
            {"action": "click", "x": 500, "y": 616, "target": "Learn more link"},
            {"x": 420, "y": 260},
            {"action": "fail", "reason": "x"},
        )
        agent(desk, chat, refine=True).run("t")
        click = next(c for c in desk.calls if c[0] == "Click")
        self.assertEqual(("Click", 640.0, 850.0, 1, 1), click)
        ask = " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")
        self.assertIn("Learn more link", ask)
        self.assertIn("1280x720", ask)

    def test_refine_not_found_keeps_the_original_point(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        chat = scripted(
            {"action": "click", "x": 640, "y": 360, "target": "OK button"},
            {"x": None},
            {"action": "fail", "reason": "x"},
        )
        agent(desk, chat, refine=True).run("t")
        self.assertIn(("Click", 960.0, 540.0, 1, 1), desk.calls)

    def test_no_target_no_refine_call(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        chat = scripted({"action": "click", "x": 640, "y": 360}, {"action": "fail", "reason": "x"})
        agent(desk, chat, refine=True).run("t")
        self.assertEqual(2, len(chat.seen))


class ProgressTests(unittest.TestCase):
    def test_aliases_are_normalized(self):
        acts = ff_agent.parse_actions(
            '{"actions":[{"action":"triple_click","x":1,"y":2},{"action":"press","keys":"enter"},'
            '{"action":"left_click","x":1,"y":2},{"action":"hotkey","key":"ctrl+s"},'
            '{"action":"write","text":"a"}]}'
        )
        self.assertEqual(["click", "key", "click", "key", "type"], [a["action"] for a in acts])
        self.assertEqual(3, acts[0]["count"])
        self.assertEqual("ctrl+s", acts[3]["keys"])

    def test_dead_clicks_with_drifting_coordinates_are_caught(self):
        desk = FakeDesktop(frames=[png("white")])
        replies = [{"action": "click", "x": 440 + i % 3, "y": 357} for i in range(40)]
        chat = scripted(*replies)
        out = agent(desk, chat).run("t")
        self.assertEqual("stuck", out["status"])
        self.assertLessEqual(out["steps"], 7)
        later = " ".join(p.get("text", "") for p in chat.seen[3][-1]["content"] if p["type"] == "text")
        self.assertIn("changed nothing", later)


class LoopBreakTests(unittest.TestCase):
    def test_repeat_without_change_raises_temperature(self):
        desk = FakeDesktop(frames=[png("white")])
        same = {"action": "key", "keys": "ctrl+h"}
        chat = scripted(same, same, {"action": "fail", "reason": "x"})
        agent(desk, chat).run("t")
        self.assertEqual(0.0, chat.kw[0].get("temperature", 0.0))
        self.assertGreater(chat.kw[2].get("temperature", 0.0), 0.0)

    def test_bad_reply_error_quotes_the_model(self):
        out = agent(FakeDesktop(), scripted("", "", "")).run("t")
        self.assertIn("empty reply", out["summary"])


class SchemaTests(unittest.TestCase):
    def test_every_model_call_is_schema_constrained(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        chat = scripted(
            {"actions": [{"action": "click", "x": 640, "y": 360, "target": "OK"}]},
            {"x": 10, "y": 10},
            {"actions": [{"action": "done", "summary": "ok"}]},
            {"complete": True, "missing": ""},
        )
        out = agent(desk, chat, refine=True, verify=True).run("t")
        self.assertTrue(out["ok"], out)
        self.assertEqual(4, len(chat.kw))
        for kw in chat.kw:
            self.assertIn("schema", kw)
            self.assertEqual("object", kw["schema"]["type"])
        self.assertIs(chat.kw[0]["schema"], ff_agent.STEP_SCHEMA)


class ObservationTests(unittest.TestCase):
    def test_schema_requires_screen_description_first(self):
        self.assertEqual(["screen", "progress", "say", "actions"], list(ff_agent.STEP_SCHEMA["properties"]))
        self.assertIn("screen", ff_agent.STEP_SCHEMA["required"])

    def test_screen_description_is_kept_in_history(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        chat = scripted(
            {"screen": "Save dialog open, name field filled", "actions": [{"action": "key", "keys": "enter"}]},
            {"screen": "saved", "actions": [{"action": "fail", "reason": "x"}]},
        )
        agent(desk, chat).run("t")
        second = " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")
        self.assertIn("Save dialog open, name field filled", second)


class DeadActionTests(unittest.TestCase):
    def test_a_click_that_changed_nothing_gets_one_more_try_then_never_again(self):
        """a benchmark run: a fresh web page swallowed the first click and the right second one was blocked."""
        desk = FakeDesktop(frames=[png("white")])
        home = {"action": "click", "x": 377, "y": 299, "target": "Home"}
        chat = scripted(
            {"screen": "s", "actions": [home]},
            {"screen": "s", "actions": [dict(home, x=380)]},  # same spot, drifted 3 px
            {"screen": "s", "actions": [dict(home, x=378)]},
            {"screen": "s", "actions": [{"action": "key", "keys": "enter"}]},
            {"screen": "s", "actions": [{"action": "fail", "reason": "x"}]},
        )
        agent(desk, chat).run("t")
        clicks = [c for c in desk.calls if c[0] == "Click"]
        self.assertEqual(2, len(clicks))
        fourth = " ".join(p.get("text", "") for p in chat.seen[3][-1]["content"] if p["type"] == "text")
        self.assertIn("BLOCKED", fourth)
        self.assertIn(("Keys", [0xFF0D]), desk.calls)

    def test_the_same_key_twice_in_one_step_counts_as_one_try(self):
        desk = FakeDesktop(frames=[png("white")])
        tabs = {"screen": "s", "actions": [{"action": "key", "keys": "tab"}, {"action": "key", "keys": "tab"}]}
        chat = scripted(tabs, tabs, {"screen": "s", "actions": [{"action": "fail", "reason": "x"}]})
        agent(desk, chat).run("t")
        self.assertEqual(4, len([c for c in desk.calls if c[0] == "Keys"]))

    def test_a_click_elsewhere_is_allowed(self):
        desk = FakeDesktop(frames=[png("white")])
        chat = scripted(
            {"screen": "s", "actions": [{"action": "click", "x": 100, "y": 100}]},
            {"screen": "s", "actions": [{"action": "click", "x": 300, "y": 100}]},
            {"screen": "s", "actions": [{"action": "fail", "reason": "x"}]},
        )
        agent(desk, chat).run("t")
        self.assertEqual(2, len([c for c in desk.calls if c[0] == "Click"]))

    def test_a_refused_action_is_not_a_dead_one(self):
        """The gate refused it, so it never ran: asking again with a name must work, and nothing claims it ran."""

        class NameIt:
            def check(self, action, window, task):
                if not action.get("target"):
                    raise ff_agent.ff_gate.Denied("name it")

        desk = FakeDesktop(frames=[png("white")])
        bare = {"action": "click", "x": 640, "y": 360}
        model = scripted(
            json.dumps({"screen": "s", "actions": [bare]}),
            json.dumps({"screen": "s", "actions": [{**bare, "target": "Pictures"}]}),
            json.dumps({"screen": "s", "actions": [{"action": "done", "summary": "ok"}]}),
        )
        steps = []
        agent(desk, model, gate=NameIt(), on_step=steps.append).run("t")
        self.assertEqual(sum(1 for c in desk.calls if c[0] == "Click"), 1, desk.calls)
        self.assertNotIn("already ran", steps[0]["result"])

    def test_dead_set_resets_when_the_screen_changes(self):
        desk = FakeDesktop(frames=[png("white"), png("white"), png("gray"), png("gray")])
        a = {"action": "click", "x": 100, "y": 100}
        chat = scripted(
            {"screen": "s", "actions": [a]},
            {"screen": "s", "actions": [{"action": "key", "keys": "tab"}]},
            {"screen": "s", "actions": [a]},
            {"screen": "s", "actions": [{"action": "fail", "reason": "x"}]},
        )
        agent(desk, chat).run("t")
        self.assertEqual(2, len([c for c in desk.calls if c[0] == "Click"]))


class AssistantFocusTests(unittest.TestCase):
    def test_never_types_into_the_assistant_window(self):
        desk = FakeDesktop(
            windows=[
                {
                    "id": "1",
                    "title": "FreeFall",
                    "app_name": "FreeFall Assistant",
                    "wm_class": "com.freefall.assistant",
                    "focus": True,
                }
            ]
        )
        chat = scripted(
            {"screen": "s", "actions": [{"action": "type", "text": "hello"}]},
            {"screen": "s", "actions": [{"action": "fail", "reason": "x"}]},
        )
        agent(desk, chat).run("t")
        self.assertFalse(any(c[0] == "TypeText" for c in desk.calls))
        second = " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")
        self.assertIn("click the field", second)


class OwnerInPictureTests(unittest.TestCase):
    """On FreeFall's own desktop the owner working in the picture PAUSES the run; it never kills it."""

    def test_waits_while_he_works_then_looks_again(self):
        desk = FakeDesktop(frames=[png("white"), png("gray"), png("black")], idle=0)
        holds = [True, True, False]
        chat = scripted(
            {"screen": "s", "actions": [{"action": "key", "keys": "tab"}]},
            {"screen": "s", "actions": [{"action": "done", "summary": "ok"}]},
        )
        out = agent(desk, chat, hold=lambda: holds.pop(0) if holds else False).run("t")
        self.assertEqual("done", out["status"])
        first = " ".join(p.get("text", "") for p in chat.seen[0][-1]["content"] if p["type"] == "text")
        self.assertIn("the user used this desktop", first)

    def test_a_decision_made_before_he_stepped_in_is_dropped(self):
        desk = FakeDesktop(frames=[png("white"), png("gray")])
        holds = [False, True, False]  # steps in while the model is thinking
        chat = scripted(
            {"screen": "s", "actions": [{"action": "key", "keys": "tab"}]},
            {"screen": "s", "actions": [{"action": "done", "summary": "ok"}]},
        )
        agent(desk, chat, hold=lambda: holds.pop(0) if holds else False).run("t")
        self.assertFalse(any(c[0] == "Keys" for c in desk.calls))

    def test_stop_button(self):
        out = agent(FakeDesktop(), scripted(), should_stop=lambda: True).run("t")
        self.assertEqual("stopped", out["status"])


class TalkingMeanwhileTests(unittest.TestCase):
    """The user may speak at any moment: it steers the running task, at once."""

    def text_of(self, messages):
        return " ".join(p.get("text", "") for p in messages[-1]["content"] if p["type"] == "text")

    def test_what_the_user_says_reaches_the_next_decision(self):
        desk, box = FakeDesktop(), ff_llm.Inbox()
        box.put("use blue instead")
        chat = scripted({"screen": "s", "actions": [{"action": "done", "summary": "ok"}]})
        out = agent(desk, chat, inbox=box).run("draw a house")
        self.assertEqual(out["status"], "done")
        self.assertIn("draw a house", self.text_of(chat.seen[0]))
        self.assertIn("use blue instead", self.text_of(chat.seen[0]))

    def test_a_decision_made_before_it_is_dropped_and_the_loop_goes_on(self):
        desk, box = FakeDesktop(), ff_llm.Inbox()
        replies = iter([ff_llm.Interrupted(), {"screen": "s", "actions": [{"action": "done", "summary": "ok"}]}])

        def chat(messages, **kw):
            got = next(replies)
            if isinstance(got, Exception):
                box.put("not that one")
                raise got
            self.assertIn("not that one", self.text_of(messages))
            return json.dumps(got)

        out = agent(desk, chat, inbox=box).run("t")
        self.assertEqual((out["status"], out["steps"]), ("done", 1))

    def test_the_rest_of_a_batch_is_not_done_after_the_user_spoke(self):
        box = ff_llm.Inbox()

        class Desk(FakeDesktop):
            def call(self, method, *args):
                if method == "Click":
                    box.put("wait, the other one")
                return super().call(method, *args)

        desk = Desk()
        chat = scripted(
            {"screen": "s", "actions": [{"action": "click", "x": 5, "y": 5}, {"action": "type", "text": "wrong"}]},
            {"screen": "s", "actions": [{"action": "done", "summary": "ok"}]},
        )
        agent(desk, chat, inbox=box).run("t")
        self.assertFalse([c for c in desk.calls if c[0] == "TypeText"])

    def test_stop_while_the_model_thinks_ends_it(self):
        stop = []

        def chat(messages, **kw):
            stop.append(1)
            raise ff_llm.Interrupted

        out = agent(FakeDesktop(), chat, should_stop=lambda: bool(stop)).run("t")
        self.assertEqual(out["status"], "stopped")

    def test_it_can_say_something_while_it_works(self):
        said = []
        chat = scripted(
            {"screen": "s", "say": "Blue it is.", "actions": [{"action": "key", "keys": "tab"}]},
            {"screen": "s", "actions": [{"action": "done", "summary": "ok"}]},
        )
        agent(FakeDesktop(), chat, on_say=said.append).run("t")
        self.assertEqual(said, ["Blue it is."])


class NoStepLimitTests(unittest.TestCase):
    def test_a_long_task_is_never_cut_off(self):
        desk = FakeDesktop(frames=[png(c, (320, 180)) for c in ("white", "gray") * 400])
        chat = scripted(
            *[{"screen": "s", "actions": [{"action": "type", "text": f"line {i}"}]} for i in range(150)],
            {"screen": "s", "actions": [{"action": "done", "summary": "all 150"}]},
        )
        out = agent(desk, chat).run("t")
        self.assertEqual((out["status"], out["steps"]), ("done", 151))

    def test_going_round_in_circles_gets_a_hint_then_an_honest_end(self):
        """Each step changes the screen, but the same two steps on the same two screens come back for ever."""
        desk = FakeDesktop(frames=[png(c, (320, 180)) for c in ("white", "gray") * 400])
        a, b = {"action": "click", "x": 100, "y": 100}, {"action": "key", "keys": "esc"}
        chat = scripted(*[{"screen": "s", "actions": [a if i % 2 == 0 else b]} for i in range(200)])
        out = agent(desk, chat).run("t")
        self.assertEqual(out["status"], "stuck")
        self.assertLess(out["steps"], 40)
        self.assertTrue(
            any(
                "circles" in self_text
                for self_text in (
                    " ".join(p.get("text", "") for p in m[-1]["content"] if p["type"] == "text") for m in chat.seen
                )
            )
        )


class ClipTests(unittest.TestCase):
    """The model sees a short clip of what happened since its last look, not only how it ended."""

    def video(self, messages):
        return [p["video_url"]["url"] for p in messages[-1]["content"] if p["type"] == "video_url"]

    def test_a_message_that_came_and_went_is_in_the_clip(self):
        a = agent(FakeDesktop(frames=[png("white"), png("red"), png("white")]), None, clip=True)
        frame = a.grab()
        a.film()
        a.film()
        got = self.video(a._messages("t", frame, [], ""))
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].startswith("data:video/jpeg;base64,"))
        self.assertEqual(len(got[0].split(",")) - 1, 3)

    def test_nothing_happened_means_no_clip(self):
        a = agent(FakeDesktop(), None, clip=True)
        frame = a.grab()
        for _ in range(5):
            a.film()
        self.assertEqual(self.video(a._messages("t", frame, [], "")), [])

    def test_long_films_are_thinned_out_but_keep_both_ends(self):
        shots = [png(((i % 2) * 150 + i * 3,) * 3) for i in range(30)]
        a = agent(FakeDesktop(frames=[*shots, shots[-1]]), None, clip=True)
        frame = a.grab()
        for _ in range(29):
            a.film()
        self.assertEqual(len(self.video(a._messages("t", frame, [], ""))[0].split(",")) - 1, ff_agent.CLIP_FRAMES)

    def test_a_model_without_video_still_works(self):
        """The server refuses the clip once: go on with pictures, do not ask again."""
        desk = FakeDesktop(frames=[png(c) for c in ("white", "red") * 50])
        sent = []

        def chat(messages, **kw):
            sent.append(bool(self.video(messages)))
            if sent[-1]:
                raise ff_llm.ModelError(400, "video is not supported")
            return json.dumps(
                {
                    "screen": "s",
                    "actions": [
                        {"action": "key", "keys": "tab"} if len(sent) < 5 else {"action": "done", "summary": "ok"}
                    ],
                }
            )

        out = agent(desk, chat, clip=True).run("t")
        self.assertEqual(out["status"], "done")
        self.assertLessEqual(sent.count(True), 1)


if __name__ == "__main__":
    unittest.main()
