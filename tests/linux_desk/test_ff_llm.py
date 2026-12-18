"""Streaming model calls that stop the moment the user says something. Real HTTP against a tiny local server."""

from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from unittest import mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "clients/linux-desk"))
import ff_llm  # noqa: E402


def delta(**d):
    return {"choices": [{"delta": d}]}


class Handler(BaseHTTPRequestHandler):
    script: list = []  # dicts to stream, numbers to sleep, or ("json", status, body) as a plain answer
    gone = threading.Event()
    seen: dict = {}

    def do_POST(self):
        type(self).seen = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if isinstance(self.script, tuple):
            _, status, body = self.script
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            for item in self.script:
                if isinstance(item, (int, float)):
                    time.sleep(item)
                    continue
                self.wfile.write(b"data: " + json.dumps(item).encode() + b"\n\n")
                self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            type(self).gone.set()

    def log_message(self, *a):
        pass


class CompleteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/v1/chat/completions"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def ask(self, script, **kw):
        Handler.script = script
        Handler.gone.clear()
        return ff_llm.complete(self.url, {"model": "m", "messages": []}, **kw)

    def test_text_and_tool_calls_are_put_together(self):
        got = []
        out = self.ask(
            [
                delta(role="assistant", content=""),
                delta(content="I will "),
                delta(content="open it."),
                delta(tool_calls=[{"index": 0, "id": "a", "function": {"name": "open_app"}}]),
                delta(tool_calls=[{"index": 0, "function": {"arguments": '{"name": '}}]),
                delta(tool_calls=[{"index": 0, "function": {"arguments": '"steam"}'}}]),
                delta(tool_calls=[{"index": 1, "id": "b", "function": {"name": "media", "arguments": "{}"}}]),
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ],
            on_text=got.append,
        )
        self.assertEqual(out["content"], "I will open it.")
        self.assertEqual(
            [(c["id"], c["type"], c["function"]) for c in out["tool_calls"]],
            [
                ("a", "function", {"name": "open_app", "arguments": '{"name": "steam"}'}),
                ("b", "function", {"name": "media", "arguments": "{}"}),
            ],
        )
        self.assertEqual((out["finish"], got[-1], Handler.seen["stream"]), ("tool_calls", "I will open it.", True))

    def test_speaking_stops_it_at_once_and_hangs_up(self):
        said = threading.Event()
        threading.Timer(0.3, said.set).start()
        t = time.monotonic()
        with self.assertRaises(ff_llm.Interrupted):
            self.ask([delta(content="a"), 1.5, *[delta(content="b" * 60000) for _ in range(40)]], cancel=said.is_set)
        self.assertLess(time.monotonic() - t, 0.8)
        self.assertTrue(Handler.gone.wait(5))  # the server sees the hang-up and stops generating

    def test_already_interrupted_sends_nothing(self):
        Handler.seen = {}
        with self.assertRaises(ff_llm.Interrupted):
            self.ask([delta(content="a")], cancel=lambda: True)
        self.assertEqual(Handler.seen, {})

    def test_interrupted_while_still_connecting_sends_nothing(self):
        """Review the reader went on alone, so the server worked out an answer nobody wanted."""
        Handler.seen, Handler.script = {}, [delta(content="a")]
        connect, cut = ff_llm.http.client.HTTPConnection.connect, threading.Event()

        def slow(conn):
            cut.wait(2)
            time.sleep(0.2)
            connect(conn)

        said = threading.Event()
        threading.Timer(0.1, said.set).start()
        with mock.patch.object(ff_llm.http.client.HTTPConnection, "connect", slow):
            with self.assertRaises(ff_llm.Interrupted):
                self.ask([delta(content="a")], cancel=said.is_set)
            cut.set()
            time.sleep(0.8)
        self.assertEqual(Handler.seen, {})

    def test_long_answers_are_fine_silence_is_not(self):
        out = self.ask([x for _ in range(5) for x in (delta(content="x"), 0.2)], idle=0.6)
        self.assertEqual(out["content"], "xxxxx")
        with self.assertRaises(OSError):
            self.ask([delta(content="x"), 1.5], idle=0.4)

    def test_errors_carry_the_servers_words(self):
        with self.assertRaises(ff_llm.ModelError) as got:
            self.ask(("json", 400, {"error": {"message": "video is not supported"}}))
        self.assertEqual((got.exception.status, str(got.exception)), (400, "video is not supported"))

    def test_a_server_that_does_not_stream_works_too(self):
        out = self.ask(("json", 200, {"choices": [{"message": {"content": "hi"}, "finish_reason": "length"}]}))
        self.assertEqual((out["content"], out["tool_calls"], out["finish"]), ("hi", [], "length"))


class InboxTests(unittest.TestCase):
    def test_what_is_said_meanwhile_is_kept_in_order_and_taken_once(self):
        box = ff_llm.Inbox()
        self.assertFalse(box.pending())
        box.put("make it blue")
        box.put("and bigger")
        self.assertTrue(box.pending())
        self.assertEqual((box.take(), box.take(), box.pending()), (["make it blue", "and bigger"], [], False))

    def test_stop_words(self):
        for text in (
            "stop",
            "Stop!",
            "stop it",
            "cancel that",
            "please stop",
            "okay stop",
            "never mind",
            "abort",
            "stop now please",
        ):
            self.assertTrue(ff_llm.means_stop(text), text)
        for text in (
            "stop the music",
            "don't stop",
            "stop at the second page",
            "cancel my subscription on netflix",
            "use blue",
            "",
            "stop steam",
        ):
            self.assertFalse(ff_llm.means_stop(text), text)


if __name__ == "__main__":
    unittest.main()
