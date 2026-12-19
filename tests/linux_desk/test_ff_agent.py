"""ff_agent: the see -> decide -> act loop that drives ANY app ."""

from __future__ import annotations

import functools
import io
import json
import sys
import os
import shutil
import subprocess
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


class SecondLookTests(unittest.TestCase):
    """the zoomed second look moved a click from the middle of "Your name" to beside "Email" (3 of 8 targets on
    that form missed). On 49 targets with known places: 49 hit without it, 48 with it."""

    def click(self, size, *answers):
        desk, chat = FakeDesktop(frames=[png("white", size)]), scripted(*answers)
        real = desk.call
        call = lambda m, *a: {"width": size[0], "height": size[1], "scale": 1.0} if m == "Geometry" else real(m, *a)  # noqa: E731
        a = agent(desk, chat, refine=True)
        a.call = call
        a.act(a.grab(), {"action": "click", "target": "Your name field", "x": 640, "y": 360})
        return next(c for c in desk.calls if c[0] == "Click")[1:3], len(chat.seen)

    def test_no_second_look_when_the_model_saw_every_pixel(self):
        self.assertEqual(self.click((1280, 720), {"found": True, "x": 1000, "y": 500}), ((640.0, 360.0), 0))

    def test_a_small_correction_on_a_big_screen_is_taken(self):
        self.assertEqual(self.click((1920, 1080), {"found": True, "x": 660, "y": 360}), ((970.0, 540.0), 1))

    def test_a_big_correction_needs_a_second_look_that_agrees(self):
        far = {"found": True, "x": 840, "y": 560}  # +100, +100 px
        self.assertEqual(self.click((1920, 1080), far, {"found": True, "x": 640, "y": 360}), ((1060.0, 640.0), 2))
        self.assertEqual(self.click((1920, 1080), far, far), ((960.0, 540.0), 2))
        self.assertEqual(self.click((1920, 1080), far, {"found": False, "x": 0, "y": 0}), ((960.0, 540.0), 2))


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

    def test_open_knows_a_window_by_its_program_name_too(self):
        """Benchmark: "nautilus" is the window "Files"; it stayed behind and the step ended in an error after 12 s."""
        files = {"id": "7", "title": "Home", "app_name": "Files", "wm_class": "org.gnome.Nautilus", "focus": False}
        desk, now = FakeDesktop(windows=[files, dict(self.FOX)]), [0.0]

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
        self.assertIn("Files", a.act(a.grab(), {"action": "open", "app": "nautilus"}))
        self.assertIn(("Activate", "7"), desk.calls)

    def test_the_last_check_compares_folders(self):
        """Benchmark: a file of the same name in the home folder was renamed instead of the one in Documents."""
        chat = scripted({"action": "done", "summary": "renamed"}, {"complete": True, "missing": ""})
        agent(FakeDesktop(), chat, verify=True).run("rename notes-old.txt in my documents")
        asked = json.dumps(chat.seen[1])
        self.assertIn("in the folder the task names", asked)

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

    def test_the_paint_apps_shape_menu_only_if_the_task_needs_it(self):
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
        with self.assertRaisesRegex(
            ff_agent.AgentError, "already set"
        ):  # insisting opened it, and it swallowed the next strokes
            a.act(a.grab(), menu)
        a.task = "draw a circle that is not filled"
        a.act(a.grab(), menu)
        self.assertEqual(1, len([c for c in desk.calls if c[0] == "Click"]))


class HeldKeyTests(unittest.TestCase):
    def test_ctrl_and_shift_clicks(self):
        desk = FakeDesktop()
        a = agent(desk, None)
        said = a.act(a.grab(), {"action": "click", "target": "b.pdf", "x": 640, "y": 360, "hold": "ctrl+shift"})
        self.assertIn("with ctrl+shift held", str(said))
        self.assertIn(("ClickHolding", 960.0, 540.0, 1, 1, [0xFFE3, 0xFFE1]), desk.calls)
        for bad in ("super", "a", "ctrl+alt+delete"):
            with self.assertRaises(ff_agent.AgentError):
                a.act(a.grab(), {"action": "click", "target": "b", "x": 1, "y": 1, "hold": bad})

    def test_a_lone_shift_before_a_click_means_hold_it(self):
        """In every tidy run: click, key shift, click selected one file; up to 13 of 20 steps went on it."""

        def parsed(*acts):
            return [(a["action"], a.get("hold")) for a in ff_agent.parse_actions(json.dumps({"actions": list(acts)}))]

        click, key = {"action": "click", "x": 1, "y": 1}, lambda k: {"action": "key", "keys": k}
        self.assertEqual(
            [("click", None), ("click", "shift"), ("key", None)], parsed(click, key("shift"), click, key("ctrl+x"))
        )
        self.assertEqual(
            [("click", None), ("click", "ctrl"), ("wait", None), ("click", "ctrl")],
            parsed(click, key("Ctrl"), click, {"action": "wait", "ms": 300}, click),
        )
        self.assertEqual(
            [("click", "ctrl")], parsed(key("shift"), {**click, "hold": "ctrl"})
        )  # what it says itself wins
        self.assertEqual(
            [("click", "ctrl"), ("type", None), ("click", None)],
            parsed(key("ctrl"), click, {"action": "type", "text": "a"}, click),
        )
        self.assertEqual(
            [("key", None), ("type", None)], parsed(key("shift"), {"action": "type", "text": "a"})
        )  # no click: a key
        self.assertEqual([("key", None)], parsed(key("ctrl")))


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
        chat = scripted({"found": True, "x": 300, "y": 300})  # the same place, seen at 2x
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
            {"x": 640, "y": 360},  # the look from (640, 850): crop x0=320, y0=670, so its middle: confirmed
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
            {"x": 640, "y": 360},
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

    def test_a_tooltip_does_not_hide_the_circle(self):
        """Benchmark: 86 steps of palette open, palette closed; a tooltip here and there made each screen "new"."""

        def shot(colour, n):
            from PIL import Image

            im = Image.new("RGB", (320, 180), colour)
            im.putpixel((n % 300, 5), (255, 0, 0))
            buf = io.BytesIO()
            im.save(buf, "PNG")
            return buf.getvalue()

        desk = FakeDesktop(frames=[shot(("white", "gray")[i % 2], i) for i in range(800)])
        a, b = {"action": "click", "x": 100, "y": 100}, {"action": "key", "keys": "esc"}
        out = agent(desk, scripted(*[{"screen": "s", "actions": [a if i % 2 == 0 else b]} for i in range(200)])).run(
            "t"
        )
        self.assertEqual(out["status"], "stuck")
        self.assertLess(out["steps"], 40)


class RenameTests(unittest.TestCase):
    """Benchmark: the new name wrapped in the file list, was read as .txt.txt, and renamed 8 times more."""

    def test_the_disk_is_asked_after_a_rename(self):
        self.assertTrue(ff_agent.may_save({"action": "click", "target": "Rename button", "x": 1, "y": 1}))
        self.assertFalse(ff_agent.may_save({"action": "click", "target": "notes.txt", "x": 1, "y": 1}))

    def test_the_whole_name_is_replaced_and_a_wrapped_name_is_known(self):
        line = next(l for l in ff_agent.AGENT_PROMPT.split("\n- ") if l.startswith("Files:"))
        for part in ("f2, ctrl+a, full new name, enter", "wraps over two lines"):
            self.assertIn(part, line)


class AlreadyOpenTests(unittest.TestCase):
    """Benchmark: "open the calculator" with the calculator in front started a second, third, fourth and fifth."""

    def opened(self, what, **win):
        asked = []
        desk = FakeDesktop(
            windows=[
                {
                    "id": "1",
                    "title": "Calculator",
                    "app_name": "Calculator",
                    "focus": True,
                    "wm_class": "org.gnome.Calculator",
                    **win,
                }
            ]
        )
        a = agent(desk, None, open_app=lambda n: asked.append(n) or {"ok": True})
        try:
            return asked, a.act(a.grab(), {"action": "open", "app": what})
        except ff_agent.AgentError as exc:
            return asked, str(exc)

    def test_an_app_in_front_is_not_started_again(self):
        for name in ("gnome-calculator", "Calculator", "org.gnome.Calculator"):
            asked, said = self.opened(name)
            self.assertEqual([], asked, name)
            self.assertIn("already open and in front", said)

    def test_anything_else_still_opens(self):
        for name, win in (
            ("gnome-text-editor", {}),
            ("Calculator", {"focus": False, "title": "Converter"}),
            ("/home/u/calculator", {}),
            ("https://calculator.net/calculator", {}),
        ):
            self.assertEqual([name], self.opened(name, **win)[0])

    def test_a_crash_reporter_is_not_the_browser(self):
        for win in (
            {"title": "Firefox Crash Reporter", "app_name": "Firefox", "wm_class": "firefox_firefox"},
            {"title": "", "app_name": "Firefox", "wm_class": "crashreporter"},
        ):
            self.assertEqual(["firefox"], self.opened("firefox", **win)[0])


class LastWaitTests(unittest.TestCase):
    """A message shown for 1.2 s was over before the model's 1.5 s wait was: it looked too late, four times in a row."""

    def waited(self, acts, frames):
        slept = []
        desk = FakeDesktop(frames=[png(c, (320, 180)) for c in frames])
        a = ff_agent.Agent(
            call=desk.call,
            chat=scripted(
                {"screen": "s", "actions": acts}, {"screen": "s", "actions": [{"action": "done", "summary": "k"}]}
            ),
            sleep=slept.append,
            verify=False,
            refine=False,
            settle_max=0.0,
            late=0.0,
        )
        a.run("t")
        return sum(slept)

    def test_a_last_wait_ends_when_something_appeared_and_stands_still(self):
        self.assertLess(
            self.waited([{"action": "wait", "ms": 3000}], ["white", "white", "gray", "gray", "gray", "gray", "gray"]),
            1.5,
        )

    def test_it_runs_its_full_time_when_nothing_happens_or_more_follows(self):
        self.assertGreaterEqual(self.waited([{"action": "wait", "ms": 3000}], ["white"]), 2.9)
        self.assertGreaterEqual(
            self.waited(
                [{"action": "wait", "ms": 3000}, {"action": "key", "keys": "tab"}],
                ["white", "white", "gray", "gray", "gray", "gray"],
            ),
            2.9,
        )


class AllDayTests(unittest.TestCase):
    """Benchmark, 70 tasks on one desktop: 65 windows and 3.1 GB at the end; windows behind others could not be reached."""

    def wins(self, n, **last):
        out = [
            {
                "id": str(i),
                "title": f"file{i}.txt (~/Documents) - Text Editor",
                "app_name": "Text Editor",
                "focus": False,
                "wm_class": "org.gnome.TextEditor",
                "user_time": i,
                "minimized": False,
            }
            for i in range(1, n + 1)
        ]
        out[-1].update(focus=True, **last)
        return out

    def desk(self, wins, stays=()):
        desk = FakeDesktop(windows=wins)
        call = desk.call

        def closing(method, *args):
            if method == "Close" and args[0] not in stays:
                desk.wins = [w for w in desk.wins if w["id"] != args[0]]
            if method == "Activate":
                for w in desk.wins:
                    w["focus"] = w["id"] == args[0]
            return call(method, *args)

        desk.call = closing
        return desk

    def test_only_the_oldest_of_its_own_windows_are_closed(self):
        desk = self.desk(self.wins(ff_agent.KEEP_WINDOWS + 4))
        mine = {"1", "2", "3", "5", "6"}  # 4 is the user's
        ff_agent.tidy(desk.call, mine, sleep=lambda s: None)
        self.assertEqual(["1", "2", "3", "5"], [c[1] for c in desk.calls if c[0] == "Close"])
        self.assertEqual({"6"}, mine)

    def test_few_windows_are_left_alone_and_so_is_unsaved_work(self):
        desk = self.desk(self.wins(ff_agent.KEEP_WINDOWS))
        ff_agent.tidy(desk.call, {"1", "2"}, sleep=lambda s: None)
        self.assertFalse([c for c in desk.calls if c[0] == "Close"])
        wins = self.wins(ff_agent.KEEP_WINDOWS + 6)
        for w, title in zip(
            wins,
            (
                "*Unsaved file",
                "\u2022 poem.txt - Text Editor",
                "Untitled 1 \u2014 LibreOffice Calc",
                "New Document (Draft) - Text Editor",
            ),
        ):
            w["title"] = title
        desk = self.desk(wins)
        ff_agent.tidy(desk.call, {"1", "2", "3", "4", "5"}, sleep=lambda s: None)
        self.assertEqual(["5"], [c[1] for c in desk.calls if c[0] == "Close"])

    def test_a_window_that_asks_before_closing_is_kept(self):
        desk = self.desk(self.wins(ff_agent.KEEP_WINDOWS + 1), stays={"1"})
        mine = {"1"}
        ff_agent.tidy(desk.call, mine, sleep=lambda s: None)
        self.assertIn(("Keys", [0xFF1B]), desk.calls)  # its question is answered with escape: cancel
        self.assertEqual(set(), mine)  # and it is not asked again

    def test_a_run_remembers_what_it_opened_unless_the_user_was_in_there(self):
        for busy, want in ((False, {"2"}), (True, set())):
            desk, mine = FakeDesktop(windows=self.wins(1)), set()
            holds = [True, False] if busy else []

            def opened(_name, desk=desk):
                desk.wins = self.wins(2)
                return {"ok": True}

            chat = scripted(
                {"screen": "s", "actions": [{"action": "open", "app": "Clocks"}]},
                {"screen": "s", "actions": [{"action": "done", "summary": "k"}]},
            )
            agent(
                desk, chat, open_app=opened, mine=mine, hold=lambda holds=holds: holds.pop(0) if holds else False
            ).run("t")
            self.assertEqual(want, mine)

    def test_open_goes_to_a_window_by_its_title(self):
        for name in ("Text Editor: file2.txt (~/Documents) - Text Editor", "file2.txt (~/Documents) - Text Editor"):
            desk, asked = self.desk(self.wins(4)), []
            a = agent(desk, None, open_app=lambda n, asked=asked: asked.append(n) or {"ok": True})
            said = a.act(a.grab(), {"action": "open", "app": name})
            self.assertEqual(([], ("Activate", "2")), (asked, next(c for c in desk.calls if c[0] == "Activate")))
            self.assertIn("in front", said)

    def test_a_window_behind_is_known_by_the_name_of_the_app_that_was_started(self):
        """gnome-control-center is the app "Settings": twice 12 s and an error."""
        wins = self.wins(2)
        wins[0].update(app_name="Settings", wm_class="org.gnome.Settings", title="Settings")
        desk = self.desk(wins)
        t = [0.0]

        def clock():
            t[0] += 0.3
            return t[0]

        a = ff_agent.Agent(
            call=desk.call,
            chat=None,
            sleep=lambda s: None,
            clock=clock,
            refine=False,
            open_wait=12.0,
            open_app=lambda n: {"ok": True, "app": "Settings"},
        )
        self.assertIn("Settings", a.act(a.grab(), {"action": "open", "app": "gnome-control-center"}))

    def test_the_address_bar_is_reached_by_its_shortcut(self):
        bar = {"action": "click", "target": "Address bar", "x": 400, "y": 59}
        desk = FakeDesktop(
            windows=[
                {"id": "1", "title": "Thank you", "app_name": "Firefox", "wm_class": "firefox_firefox", "focus": True}
            ]
        )
        a = agent(desk, None)
        a.act(a.grab(), bar)
        self.assertEqual([("Keys", [0xFFE3, ord("l")])], [c for c in desk.calls if c[0] in ("Keys", "Click")])
        desk = FakeDesktop()  # not a browser: a click
        a = agent(desk, None)
        a.act(a.grab(), bar)
        self.assertTrue([c for c in desk.calls if c[0] == "Click"])

    def test_the_next_window_of_an_app_has_a_shortcut(self):
        self.assertEqual([[0xFFE9, 0x60]], ff_desktop.combo_keysyms("alt+`"))

    def test_the_extension_brings_windows_that_ask_to_the_front_on_the_own_desktop_only(self):
        share = Path(ff_agent.__file__).parent / "share/gnome-shell"
        src = next(share.glob("freefall-windows*")).joinpath("extension.js").read_text()
        own = src.index("if (GLib.getenv('FREEFALL_DESK')) {")
        self.assertLess(own, src.index("'window-demands-attention'"))
        self.assertLess(src.index("'window-demands-attention'"), src.index("this._dbus = "))
        self.assertIn("this._attention?.forEach(id => global.display.disconnect(id))", src)

    @unittest.skipUnless(shutil.which("node"), "needs node to run the extension's own code")
    def test_the_overlay_keeps_its_bottom_right_corner(self):
        """Bigger and smaller again left it at the upper left corner of the bigger view."""
        share = Path(ff_agent.__file__).parent / "share/gnome-shell"
        src = next(share.glob("freefall-windows*")).joinpath("extension.js").read_text()
        code = src[src.index("const corners = new Map()") : src.index("function parkOverlay(w)")]
        code = code.replace("new Mtk.Rectangle(", "(")
        fake = """
            const OVERLAY_CLASS = 'x', area = {x: 0, y: 28, width: 1920, height: 1052};
            let grabbed = false;
            const global = {display: {is_grabbed: () => grabbed, get_monitor_index_for_rect: () => 0}};
            const f = {x: 1424, y: 604, width: 480, height: 460};
            const w = {get_wm_class: () => 'x', get_compositor_private: () => true, get_frame_rect: () => ({...f}),
                get_work_area_for_monitor: () => area, move_frame: (_u, x, y) => set({x, y})};
            const seen = [], set = to => { Object.assign(f, to); holdCorner(w); holdCorner(w); };
            const step = to => { set(to); seen.push([f.x, f.y, f.width, f.height]); };
        """
        steps = """
            holdCorner(w);
            step({x: 624, y: 161, width: 1296, height: 919});  // bigger: GNOME pushed it onto the screen
            step({width: 480, height: 460});                   // smaller
            step({x: 40, y: 60});                              // the user moves it
            step({width: 1296, height: 919});                  // no room up there: stays on the screen
            step({width: 480, height: 460});
            step({x: 960, y: 28, width: 960, height: 1052});   // snapped to the right half
            step({x: 40, y: 60, width: 480, height: 460});
            grabbed = true; step({width: 600});                // resized by hand at the right edge
            grabbed = false; step({height: 300});
            area.height = 800;                                 // a screen too small for the bigger view
            step({x: 40, y: 28, width: 1296, height: 919});
            step({width: 600, height: 300});
            console.log(JSON.stringify(seen));
        """
        out = subprocess.run(["node", "-e", fake + code + steps], capture_output=True, text=True, timeout=30)
        self.assertEqual("", out.stderr)
        self.assertEqual(
            [
                [608, 145, 1296, 919],
                [1424, 604, 480, 460],
                [40, 60, 480, 460],
                [0, 28, 1296, 919],
                [40, 60, 480, 460],
                [960, 28, 960, 1052],
                [40, 60, 480, 460],
                [40, 60, 600, 460],
                [40, 220, 600, 300],
                [40, 28, 1296, 919],
                [40, 220, 600, 300],
            ],
            json.loads(out.stdout),
        )

    def test_gnome_shell_in_a_task_is_no_wish_for_a_terminal(self):
        self.assertFalse(ff_agent.TERMINALS.search("turn on dark mode in GNOME Shell"))
        self.assertTrue(ff_agent.TERMINALS.search("run it in a shell"))


class SavedIsSavedTests(unittest.TestCase):
    """Benchmark: ctrl+s wrote the file, nothing moved on screen, the model saw an unsaved dot that was not
    there, saved again and again and then said "that did not work"."""

    def run_it(self, writes):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home}):
            desk = FakeDesktop()
            call = desk.call

            def save(method, *args):
                if method == "Keys" and writes:
                    Path(home, "poem.txt").write_text("Golden Days")
                return call(method, *args)

            desk.call = save
            chat = scripted(
                *[{"screen": "s", "actions": [{"action": "key", "keys": "ctrl+s"}]}] * 7,
                *[{"screen": "s", "actions": [{"action": "done", "summary": "ok"}]}] * 3,
            )
            out = agent(desk, chat).run("t")
            return out, " ".join(p.get("text", "") for p in chat.seen[1][-1]["content"] if p["type"] == "text")

    def test_a_file_written_by_the_step_is_said_and_counts_as_progress(self):
        out, told = self.run_it(True)
        self.assertIn("This step wrote ~/poem.txt to disk", told)
        self.assertNotIn("changed nothing", told)
        self.assertNotEqual("blocked", out["status"])

    def test_nothing_is_claimed_when_nothing_was_written(self):
        _out, told = self.run_it(False)
        self.assertNotIn("to disk: ", told)
        self.assertNotIn("This step wrote", told)


class PaintFactsTests(unittest.TestCase):
    """Benchmark: a light gray square was read as "still red" for 60 steps, and a sun was drawn 14 times on the tool list."""

    def desk(self, colour="#deddda", **win):
        from PIL import Image

        im = Image.new("RGB", (1280, 720), "white")
        im.paste(Image.new("RGB", (16, 16), colour), (84, 687))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        desk = FakeDesktop(
            frames=[buf.getvalue()],
            windows=[
                {
                    "id": "1",
                    "title": "Unsaved file",
                    "app_name": "Drawing",
                    "focus": True,
                    "maximized": True,
                    "wm_class": "com.github.maoschanz.drawing",
                    **win,
                }
            ],
        )
        call = desk.call
        desk.call = lambda m, *a: {"width": 1280, "height": 720, "scale": 1.0} if m == "Geometry" else call(m, *a)
        return desk

    def told(self, desk):
        a = agent(desk, None)
        return str(a._messages("t", a.grab(), [], "")[-1]["content"][0]["text"])

    def test_it_is_told_the_colour_that_is_set_and_where_the_canvas_is(self):
        for colour, name in {
            "#deddda": "light gray",
            "#cc0000": "red",
            "#f9f06b": "yellow",
            "#99c1f1": "light blue",
            "#ffffff": "white",
            "#000000": "black",
            "#986a44": "brown",
            "#33d17a": "green",
        }.items():
            self.assertIn(f"The colour set now is {name} ", self.told(self.desk(colour)))
        self.assertIn("x 245 to 1240, y 85 to 665", self.told(self.desk()))

    def test_no_guess_where_it_cannot_know(self):
        for other in ({"wm_class": "org.gnome.Nautilus", "app_name": "Files"}, {"maximized": False}, {"focus": False}):
            self.assertNotIn("colour set now", self.told(self.desk(**other)))
        self.assertNotIn("colour set now", self.told(FakeDesktop()))

    def test_a_stroke_beside_the_canvas_is_refused_with_the_right_place(self):
        desk = self.desk()
        a = agent(desk, None)
        with self.assertRaisesRegex(ff_agent.AgentError, "x 245 to 1240"):
            a.act(a.grab(), {"action": "draw", "points": [200, 150, 260, 150, 230, 220, 200, 150]})
        self.assertFalse([c for c in desk.calls if c[0] == "Path"])
        a.act(a.grab(), {"action": "draw", "points": [400, 150, 460, 150, 430, 220, 400, 150]})
        self.assertTrue([c for c in desk.calls if c[0] == "Path"])


class DrawColourTests(PaintFactsTests):
    """Picking a colour cost the model 3 to 4 steps each time, and an open palette swallows the next stroke."""

    def paint(self, colour="#e01b24", works=True):
        """A paint app whose square takes the colour of the last swatch clicked."""
        from PIL import Image

        desk = self.desk(colour)
        call, now = desk.call, [colour]

        def paint(method, *args):
            if method == "Click" and args[1] < 600 and works:
                x, y = args[0], args[1]
                now[0] = next(ff_agent.COLOURS[n] for n, at in ff_agent.SWATCHES.items() if at == (x, y))
            if method == "Screenshot":
                im = Image.new("RGB", (1280, 720), "white")
                im.paste(Image.new("RGB", (16, 16), now[0]), (84, 687))
                im.save(args[0], "PNG")
                return True
            return call(method, *args)

        desk.call = paint
        return desk

    SHAPE = {"action": "draw", "points": [400, 150, 460, 150, 430, 220, 400, 150]}

    def test_draw_picks_its_colour_in_the_palette_with_the_mouse(self):
        desk = self.paint()
        a = agent(desk, None)
        said = a.act(a.grab(), {**self.SHAPE, "color": "yellow"})
        did = [c for c in desk.calls if c[0] in ("Click", "Keys", "Path")]
        kinds = [c[0] for c in did]
        self.assertEqual(["Click", "Click", "Path"], [k for k in kinds if k != "Keys"])
        self.assertEqual(
            ("Keys", "Keys", "Path"), (kinds[0], kinds[-2], kinds[-1])
        )  # nothing open before, nothing after
        self.assertIn("in yellow", said)

    def test_the_colour_already_set_is_not_picked_again(self):
        desk = self.paint("#e01b24")
        a = agent(desk, None)
        a.act(a.grab(), {**self.SHAPE, "color": "red"})
        self.assertFalse([c for c in desk.calls if c[0] == "Click"])

    def test_every_colour_can_be_picked(self):
        for name in ff_agent.COLOURS:
            a = agent(self.paint("#000001" if name != "black" else "#ffffff"), None)
            with mock.patch.object(ff_agent, "blank", return_value=False):  # on a wall, where white can be seen too
                self.assertIn(f"in {name}", a.act(a.grab(), {**self.SHAPE, "color": name}))

    def test_nothing_is_drawn_in_a_wrong_colour(self):
        desk = self.paint(works=False)
        a = agent(desk, None)
        with self.assertRaisesRegex(ff_agent.AgentError, "by hand"):
            a.act(a.grab(), {**self.SHAPE, "color": "yellow"})
        with self.assertRaisesRegex(ff_agent.AgentError, "by hand"):  # not the paint app
            b = agent(FakeDesktop(), None)
            b.act(b.grab(), {**self.SHAPE, "color": "yellow"})
        self.assertFalse([c for c in desk.calls if c[0] == "Path"])

    def test_the_palette_is_not_opened_by_hand(self):
        """House drawing x5: the one run that did it took 49 steps, the others 4 to 14."""
        a = agent(desk := self.paint(), None)
        square = {"action": "click", "target": "color square", "x": 93, "y": 697}
        for _ in range(3):
            with self.assertRaisesRegex(ff_agent.AgentError, '"color"'):
                a.act(a.grab(), square)
        a.act(a.grab(), square)  # it may have a reason: another tool, say
        self.assertEqual(1, len([c for c in desk.calls if c[0] == "Click"]))
        b = agent(FakeDesktop(), None)
        b.act(b.grab(), square)  # any other app

    def test_white_on_the_empty_canvas_is_refused_but_not_on_a_wall(self):
        a = agent(desk := self.paint("#ffffff"), None)
        with self.assertRaisesRegex(ff_agent.AgentError, "cannot be seen"):
            a.act(a.grab(), {**self.SHAPE, "color": "white"})
        self.assertFalse([c for c in desk.calls if c[0] == "Path"])
        with mock.patch.object(ff_agent, "blank", return_value=False):
            a.act(a.grab(), {**self.SHAPE, "color": "white"})
        from PIL import Image

        wall = Image.new("RGB", (1280, 720), "white")
        box = [(400, 150), (460, 150), (430, 220), (400, 150)]
        self.assertTrue(ff_agent.blank(wall, box))
        wall.paste(Image.new("RGB", (100, 100), "#99c1f1"), (380, 140))
        self.assertFalse(ff_agent.blank(wall, box))

    def test_the_model_may_only_name_colours_that_exist(self):
        self.assertIn(json.dumps(sorted(ff_agent.COLOURS))[1:-1], json.dumps(ff_agent.STEP_SCHEMA))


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
