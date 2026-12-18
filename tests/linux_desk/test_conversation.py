"""The owner can speak at any time, FreeFall tells what it is doing, and nothing but the task itself ends a task."""

import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

APP = Path(__file__).resolve().parents[2] / "clients/linux-desk"
sys.path.insert(0, str(APP))
import ff_llm  # noqa: E402

spec = importlib.util.spec_from_file_location("freefall_assistant_conv", APP / "freefall-assistant.py")
ffa = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ffa
spec.loader.exec_module(ffa)
CFG = {"system_prompt": "x", "safety_gate": False}


def call(tool, content=None, **args):
    return {
        "content": content,
        "tool_calls": [{"id": "c", "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}],
    }


def script(*replies):
    """A model that gives these replies in order; what it was shown is in .seen."""
    left = list(replies)

    def chat(_cfg, messages, _tools, _choice):
        chat.seen.append([dict(m) for m in messages])
        reply = left.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply() if callable(reply) else reply

    chat.seen = []
    return chat


class NoLimit(unittest.TestCase):
    """ "there should be no step limit"."""

    def test_forty_different_actions_run_to_the_end(self):
        ran = []
        chat = script(*[call("open_app", name=f"app {n}") for n in range(40)], {"content": "All forty are open."})
        out = ffa.run_turn(
            {**CFG, "max_steps": 6},
            [],
            "start my day",
            chat=chat,
            dispatch=lambda n, a, c: ran.append(a["name"]) or {"ok": True},
            ctx={},
        )
        self.assertEqual(len(ran), 40)
        self.assertEqual(out["reply"], "All forty are open.")

    def test_the_same_failing_call_again_and_again_ends_honestly(self):
        shown, n = [], [0]

        def chat(_cfg, messages, _tools, choice):
            shown.append(messages[-1])
            n[0] += 1
            return {"content": ""} if choice == "none" else call("open_app", name="blender")

        out = ffa.run_turn(
            CFG,
            [],
            "start blender",
            chat=chat,
            dispatch=lambda *_a: {"ok": False, "error": "no installed app matches 'blender'"},
            ctx={},
        )
        self.assertLessEqual(n[0], 5)
        self.assertIn("no installed app matches 'blender'", out["reply"])
        self.assertTrue(any("different" in str(m["content"]) for m in shown), shown)

    def test_repeating_what_works_is_fine(self):
        chat = script(*[call("media", action="next")] * 7, {"content": "Skipped seven songs."})
        out = ffa.run_turn(CFG, [], "skip seven songs", chat=chat, dispatch=lambda *_a: {"ok": True}, ctx={})
        self.assertEqual((len(out["tools"]), out["reply"]), (7, "Skipped seven songs."))

    def test_a_call_that_was_cut_off_is_not_run(self):
        broken = {
            "content": None,
            "finish": "length",
            "tool_calls": [
                {"id": "c", "type": "function", "function": {"name": "type_text", "arguments": '{"text": "once upon'}}
            ],
        }
        ran = []
        chat = script(broken, {"content": "That was too long for me."})
        ffa.run_turn(CFG, [], "type a novel", chat=chat, dispatch=lambda n, a, c: ran.append(a) or {"ok": True}, ctx={})
        self.assertEqual(ran, [])
        self.assertIn("cut off", chat.seen[1][-1]["content"])
        json.loads(chat.seen[1][-2]["tool_calls"][0]["function"]["arguments"])  # the server parses these again


class Narration(unittest.TestCase):
    """ "do all ten and narrate when each is done" - the words beside the tool calls were thrown away."""

    def test_words_beside_a_tool_call_are_said_before_it_runs(self):
        order = []
        chat = script(
            call("open_app", "First one now.", name="files"),
            call("open_app", "Files is open, now Firefox.", name="firefox"),
            {"content": "Both are open."},
        )
        ffa.run_turn(
            CFG,
            [],
            "start both and narrate",
            chat=chat,
            dispatch=lambda n, a, c: order.append(a["name"]) or {"ok": True},
            ctx={"say": order.append},
        )
        self.assertEqual(order, ["First one now.", "files", "Files is open, now Firefox.", "firefox"])


class SpeakAnytime(unittest.TestCase):
    """ "I can't interrupt, or speak again after the agent is working?" """

    def test_what_he_says_between_two_actions_reaches_the_next_decision(self):
        inbox = ff_llm.Inbox()
        chat = script(call("open_app", name="files"), {"content": "Opened Files only."})
        ffa.run_turn(
            CFG,
            [],
            "start files and firefox",
            chat=chat,
            ctx={"inbox": inbox},
            dispatch=lambda *_a: inbox.put("leave firefox out") or {"ok": True},
        )
        self.assertEqual(chat.seen[1][-1], {"role": "user", "content": "leave firefox out"})

    def test_he_speaks_while_the_model_is_thinking(self):
        inbox = ff_llm.Inbox()

        def interrupted():
            inbox.put("in blue")
            raise ff_llm.Interrupted

        chat = script(interrupted, {"content": "In blue then."})
        out = ffa.run_turn(CFG, [], "pick a colour", chat=chat, dispatch=None, ctx={"inbox": inbox})
        self.assertEqual(out["reply"], "In blue then.")
        self.assertEqual([m["content"] for m in chat.seen[1][1:]], ["pick a colour", "in blue"])

    def test_the_rest_of_a_batch_waits_for_the_new_words(self):
        inbox, ran = ff_llm.Inbox(), []
        both = {
            "content": None,
            "tool_calls": [call("close_app", name=n)["tool_calls"][0] | {"id": n} for n in ("files", "firefox")],
        }
        chat = script(both, {"content": "Kept Firefox."})
        ffa.run_turn(
            CFG,
            [],
            "tidy up",
            chat=chat,
            ctx={"inbox": inbox},
            dispatch=lambda n, a, c: ran.append(a["name"]) or inbox.put("not firefox") or {"ok": True},
        )
        self.assertEqual(ran, ["files"])
        answered = [m["tool_call_id"] for m in chat.seen[1] if m["role"] == "tool"]
        self.assertEqual(answered, ["files", "firefox"])  # every call needs an answer, done or not

    def test_stop_ends_it_at_once(self):
        stop = threading.Event()

        def interrupted():
            stop.set()
            raise ff_llm.Interrupted

        out = ffa.run_turn(
            CFG, [], "write a long story", chat=script(interrupted), dispatch=None, ctx={"should_stop": stop.is_set}
        )
        self.assertEqual(out["reply"], "Stopped.")

    def test_what_he_says_while_it_works_steers_stops_or_is_refused(self):
        inbox, stops, said = ff_llm.Inbox(), [], []
        heard = lambda text: ffa.interject(text, inbox, lambda: stops.append(1), said.append)  # noqa: E731
        self.assertEqual(
            [heard("make it blue"), heard("ok stop"), heard("now wipe my home folder")], ["steer", "stop", "refused"]
        )
        self.assertEqual((inbox.take(), stops, said), (["make it blue"], [1], [ffa.REFUSAL]))

    def test_words_that_arrive_with_the_last_answer_are_not_lost(self):
        inbox = ff_llm.Inbox()

        def late():
            inbox.put("and the weather?")
            return {"content": "Files is open."}

        said = []
        chat = script(late, {"content": "Sunny."})
        out = ffa.run_turn(CFG, [], "is files open", chat=chat, dispatch=None, ctx={"inbox": inbox, "say": said.append})
        self.assertEqual((said, out["reply"]), (["Files is open."], "Sunny."))

    def test_words_that_arrive_after_a_direct_action_are_not_lost(self):
        inbox = ff_llm.Inbox()
        chat = script({"content": "It is a spreadsheet."})
        out = ffa.run_turn(
            CFG,
            [],
            "switch to files",
            chat=chat,
            ctx={"inbox": inbox},
            dispatch=lambda *_a: inbox.put("what is calc") or {"ok": True, "app": "Files"},
        )
        self.assertEqual(out["reply"], "It is a spreadsheet.")


class ScreenAgentIsPartOfTheConversation(unittest.TestCase):
    def agent(self, **ctx):
        made = {}

        class Fake:
            def __init__(self, **kw):
                made.update(kw)

            def run(self, task):
                made["task"] = task
                return {"ok": True, "status": "done", "summary": "ok"}

        ffa.tool_computer(
            {"task": "make it bigger"},
            {"cfg": CFG, "desktop_call": lambda *_a: "99", "agent_cls": Fake, "index": [], **ctx},
        )
        return made

    def test_it_gets_the_inbox_the_voice_and_video_of_what_happened(self):
        inbox, say = ff_llm.Inbox(), lambda _t: None
        made = self.agent(inbox=inbox, say=say)
        self.assertIs(made["inbox"], inbox)
        self.assertIs(made["on_say"], say)
        self.assertTrue(made["clip"])
        self.assertGreater(made["film_every"], 0)
        self.assertNotIn("max_steps", made)

    def test_it_opens_files_and_pages_directly(self):
        ran = []
        with (
            mock.patch.object(ffa, "tool_open_app", lambda a, c: ran.append(("app", a["name"]))),
            mock.patch.object(ffa, "tool_open_path", lambda a, c: ran.append(("path", a["path"]))),
            mock.patch.object(ffa, "tool_open_url", lambda a, c: ran.append(("url", a["url"]))),
        ):
            for what in (
                "Firefox",
                "~/Documents/a.txt",
                "/etc/hosts",
                "http://localhost:1/x",
                "www.bbc.co.uk",
                "example.com/news",
            ):
                self.agent()["open_app"](what)
        self.assertEqual(
            ran,
            [
                ("app", "Firefox"),
                ("path", "~/Documents/a.txt"),
                ("path", "/etc/hosts"),
                ("url", "http://localhost:1/x"),
                ("url", "www.bbc.co.uk"),
                ("url", "example.com/news"),
            ],
        )

    def test_it_knows_what_it_refers_to(self):
        made = self.agent(
            history=[
                {"role": "user", "content": "draw a house"},
                {"role": "assistant", "content": "Saved as house.png."},
            ]
        )
        self.assertIn("house.png", made["background"])
        self.assertEqual(made["task"], "make it bigger")

    def test_video_can_be_turned_off(self):
        self.assertFalse(self.agent(cfg={**CFG, "video": False})["clip"])


class NoThinking(unittest.TestCase):
    """Thinking off means off: not even the extra look after two steps without effect."""

    def sent(self, thinking):
        bodies = []
        with mock.patch.object(ff_llm, "complete", lambda url, body, **kw: bodies.append(body) or {"content": "{}"}):
            import ff_agent

            ff_agent.http_chat({"chat_url": "http://x", "chat_model": "your-vision-model", "thinking": thinking})(
                [], think=True
            )
            ffa.chat_once(
                {"chat_url": "http://x", "chat_model": "your-vision-model", "thinking": thinking, "max_tokens": 9},
                [],
                [],
                "auto",
            )
        return [body["chat_template_kwargs"] for body in bodies]

    def test_off_means_off_everywhere(self):
        self.assertEqual(self.sent(False), [{"enable_thinking": False, "thinking": False}] * 2)
        self.assertEqual(self.sent(True), [{"enable_thinking": True, "thinking": True}] * 2)

    def test_the_setting_reaches_the_screen_agent(self):
        import ff_agent

        seen = []
        with mock.patch.object(ff_agent, "http_chat", lambda cfg, **kw: seen.append(cfg)):
            ScreenAgentIsPartOfTheConversation().agent(cfg={**CFG, "thinking": False})
        self.assertIs(seen[0]["thinking"], False)

    def test_what_is_installed(self):
        cfg = json.loads((APP / "assistant.json").read_text())
        self.assertEqual((cfg["chat_model"], cfg["thinking"]), ("your-vision-model", False))


class PaintingIsDoneByHand(unittest.TestCase):
    """The mouse draws, no generated picture is pasted in."""

    def test_no_picture_generator(self):
        self.assertNotIn("draw_picture", {t["function"]["name"] for t in ffa.TOOLS} | set(ffa.HANDLERS))
        self.assertNotRegex((APP / "assistant.json").read_text(), r"draw_picture|SVG")

    def test_drawing_goes_to_the_screen(self):
        for text in (
            "draw a cat and a sun",
            "open a paint app, and draw a sun and stick figure",
            "sketch a house",
            "paint me a tree",
        ):
            self.assertEqual(ffa.route_computer(text), {"name": "computer", "args": {"task": text}}, text)
        for text in ("open the drawing app", "what is a paint brush", "draw conclusions from this"):
            self.assertIsNone(ffa.route_computer(text), text)


SAY = """#!/usr/bin/python3
import os, signal, sys, time
log = os.environ["SAY_LOG"]
text = sys.argv[-1]
def gone(*_a):
    open(log, "a").write("cut " + text + "\\n"); sys.exit(143)
signal.signal(signal.SIGTERM, gone)
open(log, "a").write("start " + text + "\\n")
time.sleep(30 if text.startswith("long") else 0.05)
open(log, "a").write("end " + text + "\\n")
if text == "bad":
    print("no default audio sink", file=sys.stderr); sys.exit(4)
"""


class VoiceTests(unittest.TestCase):
    """The user speaks or presses stop: FreeFall is silent at once. Sentences never talk over each other."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "log"
        self.log.touch()
        binary = Path(tmp.name) / "say"
        binary.write_text(SAY)
        binary.chmod(0o755)
        env = mock.patch.dict(
            ffa.os.environ, {"SAY_LOG": str(self.log), "FREEFALL_ASSISTANT_JOURNAL": f"{tmp.name}/journal"}
        )
        env.start()
        self.addCleanup(env.stop)
        self.status = []
        self.voice = ffa.Voice({"say_bin": str(binary)}, on_status=self.status.append)
        self.addCleanup(self.voice.hush)

    def until(self, what):
        end = time.monotonic() + 10
        while what not in self.log.read_text():
            self.assertLess(time.monotonic(), end, self.log.read_text())
            time.sleep(0.01)

    def test_one_after_the_other(self):
        for text in ("one", "two"):
            self.voice.say(text)
        self.until("end two")
        self.assertEqual(self.log.read_text().split("\n")[:4], ["start one", "end one", "start two", "end two"])

    def test_hush_is_immediate_and_drops_what_was_waiting(self):
        self.voice.say("long story")
        self.voice.say("never heard")
        self.until("start long")
        began = time.monotonic()
        self.voice.hush()
        self.until("cut long")
        self.assertLess(time.monotonic() - began, 1.0)
        self.voice.say("next")
        self.until("end next")
        self.assertNotIn("never heard", self.log.read_text())

    def test_a_speech_problem_is_shown_in_words(self):
        self.voice.say("bad")
        end = time.monotonic() + 5
        while not any("no default audio sink" in s for s in self.status) and time.monotonic() < end:
            time.sleep(0.01)
        self.assertIn("no default audio sink", " ".join(self.status))


class RestartedDesktop(unittest.TestCase):
    """The long-running window and agent servers kept the address of a desktop that was gone."""

    def test_the_address_decides(self):
        with mock.patch.dict(ffa._DESK, {"env": {"DBUS_SESSION_BUS_ADDRESS": "unix:old"}}):
            self.assertTrue(ffa.same_desk({"DBUS_SESSION_BUS_ADDRESS": "unix:old"}))
            self.assertFalse(ffa.same_desk({"DBUS_SESSION_BUS_ADDRESS": "unix:new"}))
            self.assertFalse(ffa.same_desk(None))
        with mock.patch.dict(ffa._DESK, {"env": None}):
            self.assertFalse(ffa.same_desk({"DBUS_SESSION_BUS_ADDRESS": "unix:new"}))


class Restarting(BaseHTTPRequestHandler):
    answers = 0

    def log_message(self, *_a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        type(self).answers += 1
        ok = type(self).answers > 2
        body = json.dumps({"choices": [{"message": {"content": "back"}}]} if ok else {"error": "loading"}).encode()
        self.send_response(200 if ok else 503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ModelHiccups(unittest.TestCase):
    def test_a_restarting_model_is_waited_for(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Restarting)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        cfg = {
            "chat_url": f"http://127.0.0.1:{server.server_port}/v1",
            "chat_model": "m",
            "thinking": False,
            "max_tokens": 10,
        }
        naps = []
        out = ffa.chat_once(cfg, [], [], "auto", sleep=naps.append)
        self.assertEqual((out["content"], len(naps)), ("back", 2))


if __name__ == "__main__":
    unittest.main()
