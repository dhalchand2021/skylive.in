"""The safety gate in front of every click, key and typed text. Uses the project's real SafetyGate, offline."""

from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[2] / "clients/linux-desk"
sys.path.insert(0, str(APP))
import ff_agent  # noqa: E402
import ff_gate  # noqa: E402

try:
    ff_gate.load()
    HAVE = True
except ff_gate.GateMissing:
    HAVE = False

EDITOR = {"id": "1", "wm_class": "org.gnome.TextEditor", "app_name": "Text Editor"}
CHROME = {"id": "2", "wm_class": "google-chrome", "app_name": "Google Chrome"}
MAIL = {"id": "3", "wm_class": "org.gnome.Geary", "app_name": "Geary"}


@unittest.skipUnless(HAVE, "the freefall package is not here")
class GateTests(unittest.TestCase):
    def setUp(self):
        self.asked: list = []
        self.answer = False

        def confirm(question):
            self.asked.append(question)
            return self.answer

        self.gate = ff_gate.Gate(confirm)

    def run_all(self, window, *actions, task="write a note"):
        for a in actions:
            self.gate.check(a, window, task)

    def test_everyday_work_never_asks(self):
        self.run_all(
            EDITOR,
            {"action": "key", "keys": "ctrl+n"},
            {"action": "type", "text": "hello from freefall\nsecond line"},
            {"action": "key", "keys": "ctrl+s"},
            {"action": "type", "text": "note.txt\n"},
            {"action": "key", "keys": "backspace"},
        )
        self.run_all(
            CHROME,
            {"action": "key", "keys": "ctrl+l"},
            {"action": "type", "text": "example.com\n"},
            {"action": "click", "x": 5, "y": 5, "text": "Learn more link"},
            {"action": "scroll", "x": 1, "y": 1, "amount": 3},
            {"action": "drag", "x1": 1, "y1": 1, "x2": 9, "y2": 9},
            {"action": "draw", "points": [1, 1, 9, 9]},
        )
        self.assertEqual(self.asked, [])

    def test_a_click_without_a_name_is_refused_so_the_model_names_it(self):
        for action in (
            {"action": "click", "x": 5, "y": 5},
            {"action": "double_click", "x": 5, "y": 5, "target": "  "},
            {"action": "right_click", "x": 5, "y": 5, "text": ""},
        ):
            with self.assertRaisesRegex(ff_gate.Denied, "target"):
                self.gate.check(action, CHROME, "send it")
        self.assertEqual(self.asked, [])

    def test_the_name_may_be_in_the_reason(self):
        """The model often writes what it clicks only there."""
        self.run_all(EDITOR, {"action": "double_click", "x": 5, "y": 5, "reason": "Double-click the Pictures folder"})
        self.assertEqual(self.asked, [])
        with self.assertRaises(ff_gate.Declined):
            self.gate.check({"action": "click", "x": 5, "y": 5, "reason": "Click Send to send the mail"}, MAIL, "t")

    def test_send_buy_delete_and_close_ask_and_no_means_no(self):
        for window, action in (
            (MAIL, {"action": "click", "x": 5, "y": 5, "text": "Send button"}),
            (CHROME, {"action": "click", "x": 5, "y": 5, "text": "Buy now"}),
            (CHROME, {"action": "click", "x": 5, "y": 5, "target": "Delete repository"}),
            (CHROME, {"action": "key", "keys": "ctrl+w"}),
            (MAIL, {"action": "key", "keys": "ctrl+enter"}),
            (CHROME, {"action": "key", "keys": "delete"}),
        ):
            with self.subTest(action=action):
                before = len(self.asked)
                with self.assertRaises(ff_gate.Declined):
                    self.gate.check(action, window, "tidy up")
                self.assertEqual(len(self.asked), before + 1)
        self.answer = True
        self.gate.check({"action": "click", "x": 5, "y": 5, "text": "Send button"}, MAIL, "mail it")

    def test_return_in_a_message_box_asks(self):
        self.gate.check({"action": "click", "x": 5, "y": 5, "text": "Message box"}, CHROME, "chat")
        with self.assertRaises(ff_gate.Declined):
            self.gate.check({"action": "type", "text": "hi\n"}, CHROME, "chat")

    def test_the_address_bar_is_forgotten_when_focus_moves(self):
        self.gate.check({"action": "key", "keys": "ctrl+l"}, CHROME, "x")
        self.gate.check({"action": "key", "keys": "tab"}, CHROME, "x")
        with self.assertRaises(ff_gate.Declined):
            self.gate.check({"action": "key", "keys": "enter"}, CHROME, "x")
        self.gate.check({"action": "key", "keys": "ctrl+l"}, CHROME, "x")
        with self.assertRaises(ff_gate.Declined):
            self.gate.check({"action": "key", "keys": "enter"}, MAIL, "x")

    def test_dangerous_shell_text_is_refused_without_asking(self):
        self.answer = True
        for window in (EDITOR, CHROME):
            with self.assertRaises(ff_gate.Denied):
                self.gate.check({"action": "type", "text": "sudo rm -rf /"}, window, "x")
        self.assertEqual(self.asked, [])

    def test_with_nobody_to_ask_the_answer_is_no(self):
        with self.assertRaises(ff_gate.Declined) as caught:
            ff_gate.Gate(None).check({"action": "click", "x": 1, "y": 1, "text": "Send button"}, MAIL, "x")
        self.assertIn("Send button", str(caught.exception))


class FailClosedTests(unittest.TestCase):
    def test_a_missing_gate_stops_everything(self):
        with mock.patch.object(ff_gate, "load", side_effect=ff_gate.GateMissing("no gate")):
            with self.assertRaises(ff_gate.GateMissing):
                ff_gate.from_config({}, None)
            with self.assertRaises(ff_gate.GateMissing):
                ff_gate.from_config({"safety_gate": True}, None)
            self.assertIsNone(ff_gate.from_config({"safety_gate": False}, None))


class StubGate:
    def __init__(self, error=None):
        self.error, self.seen = error, []

    def check(self, action, window, task):
        self.seen.append((action["action"], (window or {}).get("app_name"), task))
        if self.error:
            raise self.error


class AgentGateTests(unittest.TestCase):
    """The agent loop asks the gate before anything reaches the desktop."""

    def agent(self, gate):
        calls = []

        def call(method, *args):
            calls.append(method)
            if method == "List":
                return [dict(MAIL, focus=True, title="Draft")]
            if method == "Geometry":
                return {"width": 100, "height": 100, "scale": 1}
            return True

        agent = ff_agent.Agent(call=call, chat=None, refine=False, hold=lambda: False, gate=gate, sleep=lambda _s: None)
        agent.geo = {"width": 100, "height": 100}
        agent.task = "send it"
        return agent, calls

    FRAME = ff_agent.Frame("data:,", 100, 100, 1.0, 1.0, b"")

    def test_refused_means_not_injected(self):
        for error in (ff_gate.Denied("dangerous"), ff_gate.Declined("Click Send?")):
            agent, calls = self.agent(StubGate(error))
            for action in (
                {"action": "click", "x": 1, "y": 1, "text": "Send"},
                {"action": "type", "text": "hi"},
                {"action": "key", "keys": "ctrl+enter"},
                {"action": "drag", "x1": 1, "y1": 1, "x2": 2, "y2": 2},
            ):
                with self.assertRaises(type(error)):
                    agent.act(self.FRAME, action)
            self.assertFalse({"Click", "TypeText", "Keys", "Drag"} & set(calls), calls)

    def test_allowed_means_injected_and_the_gate_knows_where(self):
        gate = StubGate()
        agent, calls = self.agent(gate)
        agent.act(self.FRAME, {"action": "click", "x": 1, "y": 1, "text": "Send"})
        self.assertIn("Click", calls)
        self.assertEqual(gate.seen, [("click", "Geary", "send it")])


class EscapeTests(unittest.TestCase):
    def test_escape_twice_within_a_second_stops(self):
        esc = ff_gate.DoubleEscape()
        self.assertFalse(esc.press(10.0))
        self.assertTrue(esc.press(10.6))
        self.assertFalse(esc.press(10.9))  # a new pair starts
        self.assertFalse(esc.press(12.5))

    def test_question_without_an_answer_is_no(self):
        shown = []
        ask = ff_gate.Question(show=shown.append, hide=lambda: shown.append(None), seconds=0.05)
        self.assertFalse(ask("Click Send?"))
        self.assertEqual(shown, ["Click Send?", None])

    def test_question_answered(self):
        ask = ff_gate.Question(
            show=lambda _q: threading.Timer(0.01, lambda: ask.answer(True)).start(), hide=lambda: None, seconds=5
        )
        self.assertTrue(ask("Click Send?"))
        ask.answer(True)  # a late click on Yes must not answer the next question
        ask.show, ask.seconds = (lambda _q: None), 0.05
        self.assertFalse(ask("Delete it?"))

    def test_every_question_and_answer_is_recorded(self):
        log = []
        ask = ff_gate.Question(show=lambda _q: None, hide=lambda: None, seconds=0.01, record=lambda *a: log.append(a))
        ask("Delete it?")
        self.assertEqual(log, [("question", {"text": "Delete it?"}), ("answer", {"text": "Delete it?", "yes": False})])


if __name__ == "__main__":
    os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    unittest.main()
