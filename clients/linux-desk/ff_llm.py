"""Calls to the model that can be cut off: whatever the user says while FreeFall works takes effect at once.

complete()   one streamed chat completion. It ends with Interrupted as soon as cancel() is true (and hangs up, so the
             server stops too). It may take as long as it needs; only silence longer than `idle` is an error.
Inbox        what the user said meanwhile, in order.
means_stop() "stop", "cancel that", "never mind": end the work instead of steering it.
"""

from __future__ import annotations

import http.client
import json
import queue
import re
import socket
import threading
import time
from urllib.parse import urlsplit


class Interrupted(Exception):
    """The user said something, or pressed stop, while the model was answering."""


class ModelError(OSError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail

    def __str__(self) -> str:
        return self.detail


def nap(seconds: float, cancel) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cancel():
            raise Interrupted
        time.sleep(0.05)


class Inbox:
    def __init__(self):
        self._texts: list = []
        self._lock = threading.Lock()

    def put(self, text: str) -> None:
        with self._lock:
            self._texts.append(text)

    def take(self) -> list:
        with self._lock:
            out, self._texts = self._texts, []
            return out

    def pending(self) -> bool:
        return bool(self._texts)


_STOP = re.compile(
    r"^(ok(ay)?|please|no|hey|freefall|just)*\s*(stop|cancel|abort|halt|quit it|never ?mind|forget it)"
    r"( (it|that|this|now|everything|working|talking|please|right now))*$"
)


def means_stop(text: str) -> bool:
    return bool(_STOP.match(re.sub(r"[^a-z ]+", "", (text or "").lower()).strip()))


def _words(raw: bytes, status: int) -> str:
    try:
        err = json.loads(raw or b"{}")
        err = err.get("error", err) if isinstance(err, dict) else err
        return str(err.get("message") or err if isinstance(err, dict) else err)[:500]
    except ValueError:
        return raw.decode("utf-8", "replace").strip()[:500] or f"HTTP {status}"


def complete(url: str, payload: dict, idle: float = 90.0, cancel=lambda: False, on_text=None) -> dict:
    """{"content", "tool_calls", "finish"}. on_text gets the whole text so far, or "" while a tool call is written."""
    if cancel():
        raise Interrupted
    at = urlsplit(url)
    kind = http.client.HTTPSConnection if at.scheme == "https" else http.client.HTTPConnection
    conn = kind(at.hostname, at.port, timeout=idle)
    lines: queue.Queue = queue.Queue()
    box: dict = {}

    def read() -> None:
        try:
            conn.connect()
            box["sock"] = conn.sock
            if box.get("over"):  # interrupted while it was still connecting: ask nothing
                conn.close()
                return
            conn.request(
                "POST",
                at.path + (f"?{at.query}" if at.query else ""),
                json.dumps({**payload, "stream": True}).encode(),
                {"Content-Type": "application/json", "Accept": "text/event-stream"},
            )
            resp = conn.getresponse()
            if resp.status != 200:
                raise ModelError(resp.status, _words(resp.read(), resp.status))
            if "event-stream" not in (resp.getheader("Content-Type") or ""):
                lines.put(json.loads(resp.read()))
            else:
                for line in resp:
                    if line.startswith(b"data:") and line[5:].strip() != b"[DONE]":
                        lines.put(json.loads(line[5:]))
            lines.put(None)
        except Exception as exc:  # noqa: BLE001 - handed to the caller's thread
            lines.put(exc if isinstance(exc, OSError) else OSError(f"{type(exc).__name__}: {exc}"))

    threading.Thread(target=read, daemon=True).start()
    text, calls, finish = "", {}, None
    waited = 0.0
    try:
        while True:
            if cancel():
                raise Interrupted
            try:
                event = lines.get(timeout=0.05)
            except queue.Empty:
                waited += 0.05
                if waited > idle:
                    raise TimeoutError(f"the model said nothing for {idle:.0f} s") from None
                continue
            waited = 0.0
            if event is None:
                break
            if isinstance(event, Exception):
                raise event
            if event.get("error"):
                raise ModelError(500, _words(json.dumps(event).encode(), 500))
            for choice in event.get("choices") or []:
                part = choice.get("delta") or choice.get("message") or {}
                finish = choice.get("finish_reason") or finish
                text += part.get("content") or ""
                for n, call in enumerate(part.get("tool_calls") or []):
                    have = calls.setdefault(
                        call.get("index", n), {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
                    )
                    have["id"] = call.get("id") or have["id"]
                    fn = call.get("function") or {}
                    have["function"]["name"] += fn.get("name") or ""
                    have["function"]["arguments"] += fn.get("arguments") or ""
                if on_text and part.get("content"):
                    on_text(text)
    finally:
        box["over"] = True
        try:
            if box.get("sock"):
                box["sock"].shutdown(socket.SHUT_RDWR)  # wakes the reader and tells the server we are gone
        except OSError:
            pass
        conn.close()
    return {"content": text, "tool_calls": [calls[k] for k in sorted(calls)], "finish": finish}
