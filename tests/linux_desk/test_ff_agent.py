"""ff_agent: the see -> decide -> act loop that drives ANY app ."""

from __future__ import annotations

import io
import json
import sys
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "clients/linux-desk"))

from PIL import Image  # noqa: E402

import ff_agent  # noqa: E402
import ff_desktop  # noqa: E402


def png(color: str = "white", size=(1920, 1080)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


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

    def test_batch_capped_at_six(self):
        many = {"actions": [{"action": "key", "keys": "tab"}] * 20}
        self.assertEqual(6, len(ff_agent.parse_actions(json.dumps(many))))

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
        step_schema = chat.kw[0]["schema"]
        enum = step_schema["properties"]["actions"]["items"]["properties"]["action"]["enum"]
        self.assertIn("click", enum)
        self.assertIn("done", enum)


class ObservationTests(unittest.TestCase):
    def test_schema_requires_screen_description_first(self):
        self.assertEqual(["screen", "actions"], list(ff_agent.STEP_SCHEMA["properties"])[:2])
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
    def test_a_click_that_changed_nothing_is_never_resent(self):
        desk = FakeDesktop(frames=[png("white")])
        home = {"action": "click", "x": 377, "y": 299, "target": "Home"}
        chat = scripted(
            {"screen": "s", "actions": [home]},
            {"screen": "s", "actions": [dict(home, x=380)]},  # same spot, drifted 3 px
            {"screen": "s", "actions": [{"action": "key", "keys": "enter"}]},
            {"screen": "s", "actions": [{"action": "fail", "reason": "x"}]},
        )
        agent(desk, chat).run("t")
        clicks = [c for c in desk.calls if c[0] == "Click"]
        self.assertEqual(1, len(clicks))
        third = " ".join(p.get("text", "") for p in chat.seen[2][-1]["content"] if p["type"] == "text")
        self.assertIn("BLOCKED", third)
        self.assertIn(("Keys", [0xFF0D]), desk.calls)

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


if __name__ == "__main__":
    unittest.main()
