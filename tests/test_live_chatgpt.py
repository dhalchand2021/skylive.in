"""ChatGPT Live (Codex realtime v3 over WebRTC): offline, with a fake call and a fake Codex."""

import asyncio

import pytest

from freefall.live import LIVE_VENDORS, make_backend
from freefall.live.agent import TOOLS, LiveAgent
from freefall.live.chatgpt import (
    CONTEXT_APPEND_MAX_BYTES,
    ChatGPTLiveBackend,
    chunks,
    map_event,
    result_text,
)
from freefall.providers.base import ProviderError

OFFER = "v=0\r\no=- 1 1 IN IP4 0.0.0.0\r\n"
ANSWER = "v=0\r\no=- 2 2 IN IP4 0.0.0.0\r\n"


class FakeCall:
    """A WebRTC call without a network: records what goes out, replays what comes in."""

    out_rate = 48_000
    owns_client_audio = False

    def __init__(self):
        self.answered: str | None = None
        self.audio: list[tuple[bytes, int]] = []
        self.sent: list[dict] = []
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.closed = False

    async def offer(self):
        return OFFER

    async def answer(self, sdp):
        self.answered = sdp

    async def send_audio(self, pcm, rate):
        self.audio.append((pcm, rate))

    async def send_event(self, event):
        self.sent.append(event)

    async def incoming(self):
        while (item := await self.inbox.get()) is not None:
            yield item

    async def close(self):
        self.closed = True
        await self.inbox.put(None)


class FakeCodex:
    """The part of CodexClient the backend uses, scripted like app-server 0.179.0."""

    def __init__(self, on_start=None):
        self.requests: list[tuple[str, dict]] = []
        self.queues: dict[str, asyncio.Queue] = {}
        self.on_start = on_start or (
            lambda q: q.put_nowait({"method": "thread/realtime/sdp", "params": {"sdp": ANSWER}})
        )

    async def request(self, method, params, timeout=60):
        self.requests.append((method, params))
        if method == "thread/start":
            return {"thread": {"id": "thr_1"}}
        if method == "thread/realtime/start":
            self.on_start(self.queues["thr_1"])
            return {}
        return {}

    def subscribe(self, thread_id):
        self.queues[thread_id] = asyncio.Queue()
        return self.queues[thread_id]

    def unsubscribe(self, thread_id):
        self.queues.pop(thread_id, None)


def backend(codex=None, call=None, **kw):
    codex = codex or FakeCodex()
    call = call or FakeCall()

    async def client():
        return codex

    return ChatGPTLiveBackend("", transport=call, client=client, **kw), codex, call


async def next_event(b, kinds):
    async for ev in b.events():
        if ev.kind in kinds:
            return ev


def test_registered_without_a_key():
    assert LIVE_VENDORS["chatgpt-live"] == "chatgpt"
    from freefall.cli import _key_vendor

    assert _key_vendor("chatgpt-live:default") is None


def test_connect_starts_v3_over_webrtc_and_answers_with_codex_sdp():
    async def run():
        b, codex, call = backend()
        await b.connect("ignored", TOOLS)
        await b.close()
        return codex, call

    codex, call = asyncio.run(run())
    methods = [m for m, _ in codex.requests]
    assert methods == ["thread/start", "thread/realtime/start", "thread/realtime/stop"]
    thread = codex.requests[0][1]
    assert thread["ephemeral"] is True and thread["sandbox"] == "read-only" and thread["approvalPolicy"] == "never"
    start = codex.requests[1][1]
    assert start["version"] == "v3"
    assert start["transport"] == {"type": "webrtc", "sdp": OFFER}
    assert start["outputModality"] == "audio"
    assert start["includeStartupContext"] is False and start["clientManagedHandoffs"] is True
    assert "model" not in start
    assert call.answered == ANSWER and call.closed


def test_api_key_error_from_codex_is_a_named_failure():
    def refuse(q):
        q.put_nowait(
            {"method": "thread/realtime/error", "params": {"message": "realtime conversation requires API key auth"}}
        )

    async def run():
        b, _, call = backend(FakeCodex(on_start=refuse))
        with pytest.raises(ProviderError, match="requires API key auth"):
            await b.connect("", TOOLS)
        return call

    assert asyncio.run(run()).answered is None


def test_no_sdp_answer_times_out():
    async def run():
        b, _, _ = backend(FakeCodex(on_start=lambda q: None), sdp_timeout_s=0.05)
        with pytest.raises(ProviderError, match="no WebRTC answer"):
            await b.connect("", TOOLS)

    asyncio.run(run())


def test_no_transport_says_so():
    async def client():
        return FakeCodex()

    b = ChatGPTLiveBackend("", transport=None, client=client)
    with pytest.raises(ProviderError, match="WebRTC transport"):
        asyncio.run(b.connect("", TOOLS))


def test_transcripts_turns_usage_and_errors_map_to_live_events():
    assert map_event({"type": "input_transcript.added", "item": {"text": " open"}}).text == " open"
    done = map_event({"type": "turn.done", "turn": {"role": "user", "transcript": " open Safari "}})
    assert (done.kind, done.text, done.final) == ("transcript_in", "open Safari", True)
    assert map_event({"type": "output_transcript.added", "item": {"text": "On it."}}).kind == "transcript_out"
    assert (
        map_event({"type": "turn.done", "turn": {"role": "assistant", "transcript": "On it."}}).kind == "turn_complete"
    )
    err = map_event({"type": "error", "error": {"message": "Unknown parameter: 'session.tools'."}})
    assert (err.kind, err.text) == ("error", "Unknown parameter: 'session.tools'.")
    u = map_event(
        {
            "type": "session.usage.updated",
            "usage": {"input_token_details": {"audio_tokens": 7}, "output_token_details": {"audio_tokens": 3}},
        }
    )
    assert (u.usage.in_audio, u.usage.out_audio) == (7, 3)
    assert map_event({"type": "session.started"}) is None


def test_delegation_becomes_the_task_tool():
    ev = map_event(
        {
            "type": "delegation.created",
            "item": {
                "id": "item_1",
                "type": "delegation",
                "target": "client",
                "content": [{"type": "input_text", "text": "please open the Safari app"}],
            },
        }
    )
    assert (ev.kind, ev.call_id, ev.name) == ("tool_call", "item_1", "task")
    assert ev.args == {"op": "delegate", "text": "please open the Safari app"}
    # Only delegations meant for us.
    assert (
        map_event({"type": "delegation.created", "item": {"id": "x", "type": "delegation", "target": "server"}}) is None
    )


def test_events_audio_and_replies_flow_through_the_call():
    async def run():
        b, _, call = backend()
        await b.connect("", TOOLS)
        await b.send_audio(b"\1\0" * 10, 16_000)
        await call.inbox.put(("audio", b"\0\1" * 480))  # 10 ms at 48 kHz
        audio = await next_event(b, {"audio_out"})
        await call.inbox.put(
            (
                "event",
                {
                    "type": "delegation.created",
                    "item": {
                        "id": "item_9",
                        "type": "delegation",
                        "target": "client",
                        "content": [{"type": "input_text", "text": "open Safari"}],
                    },
                },
            )
        )
        call_ev = await next_event(b, {"tool_call"})
        await b.send_tool_result(
            call_ev.call_id, call_ev.name, {"ok": True, "task_id": 3, "note": "the planner is working"}
        )
        await b.send_tool_result("other", "act", {"ok": True})  # v3 never asked for it: nothing sent
        await b.send_text("[Freefall note] Delegated task #3 ended (done): Safari is open")
        await b.close()
        return audio, call

    audio, call = asyncio.run(run())
    assert len(audio.audio) == 480  # resampled to 24 kHz PCM16: 240 samples
    assert call.audio == [(b"\1\0" * 10, 16_000)]
    assert call.sent == [
        {
            "type": "delegation.context.append",
            "delegation_item_id": "item_9",
            "content": [{"type": "input_text", "text": "the planner is working"}],
        },
        {
            "type": "session.context.append",
            "content": [
                {"type": "input_text", "text": "[Freefall note] Delegated task #3 ended (done): Safari is open"}
            ],
        },
    ]


def test_codex_closing_the_session_closes_the_backend():
    async def run():
        b, codex, _ = backend()
        await b.connect("", TOOLS)
        codex.queues["thr_1"].put_nowait({"method": "thread/realtime/closed", "params": {"reason": "transport"}})
        ev = await next_event(b, {"closed"})
        await b.close()
        return ev

    assert asyncio.run(run()).kind == "closed"


def test_long_text_splits_within_the_server_limit():
    text = "ü" * 400 + "x" * 300  # 1100 bytes, multibyte at the edge
    parts = chunks(text)
    assert "".join(parts) == text
    assert all(len(p.encode()) <= CONTEXT_APPEND_MAX_BYTES for p in parts)
    assert result_text({"ok": False, "error": "busy"}) == "Freefall could not start it: busy"


def test_send_frame_is_refused():
    b, _, _ = backend()
    assert asyncio.run(b.send_frame(None)) is False
    assert b.max_fps == 0 and b.delegates_only


def test_agent_offers_only_the_task_tool_and_sends_no_frames():
    class Recorder(ChatGPTLiveBackend):
        async def connect(self, system, tools):
            self.offered = [t.name for t in tools]

    async def client():
        return FakeCodex()

    class S:
        class clock:
            @staticmethod
            def now():
                return 0.0

    async def run():
        b = Recorder("", transport=FakeCall(), client=client)
        agent = LiveAgent(S(), b, resolver=None, decider=None)
        await agent.start()
        names = [t.get_coro().__name__ for t in agent.loops]
        for t in agent.loops:
            t.cancel()
        await asyncio.gather(*agent.loops, return_exceptions=True)
        return b.offered, names

    offered, loops = asyncio.run(run())
    assert offered == ["task"]
    assert "_frames" not in loops and "_events" in loops


def test_make_backend_builds_it_without_a_transport():
    from freefall.config import Config

    b = make_backend("chatgpt-live:default", Config())
    assert isinstance(b, ChatGPTLiveBackend) and b.name == "chatgpt-live:default"


def test_delegation_runs_the_planner_and_the_note_comes_back():
    class FakeSession:
        def __init__(self):
            self.clock = type("C", (), {"now": staticmethod(lambda: 0.0)})()
            self.live = None
            self.started: list[tuple[str, bool]] = []
            self.job = asyncio.get_event_loop().create_future()
            self.tasks = type("T", (), {"get": staticmethod(lambda task_id: task_id)})()

        async def start(self, text, user=True):
            self.started.append((text, user))
            return {"task_id": 7, "state": "running"}

        def describe(self, task):
            return {"state": "done", "notes": ["Safari is open"]}

        def task_outcome(self, task_id, state):
            # #2421: the watcher asks this before it writes the end note.
            return "completed" if state == "done" else None

        async def emit(self, *args, **kwargs):
            return None

        async def emit_media(self, *args, **kwargs):
            return None

    async def run():
        codex = FakeCodex()
        call = FakeCall()
        call.owns_client_audio = True
        b, _, _ = backend(codex, call)
        s = FakeSession()
        agent = LiveAgent(s, b, resolver=None, decider=None, speak=True)
        s.live = agent
        await agent.start()
        loop_names = [t.get_coro().__name__ for t in agent.loops]
        agent.feed_audio(b"\1\0" * 100)
        await call.inbox.put(
            (
                "event",
                {
                    "type": "delegation.created",
                    "item": {
                        "id": "item_42",
                        "type": "delegation",
                        "target": "client",
                        "content": [{"type": "input_text", "text": "please open Safari"}],
                    },
                },
            )
        )

        async def wait_event(kind):
            while True:
                for ev in call.sent:
                    if ev.get("type") == kind:
                        return ev
                await asyncio.sleep(0.01)

        try:
            receipt = await asyncio.wait_for(wait_event("delegation.context.append"), timeout=5)
            assert receipt["delegation_item_id"] == "item_42"
            assert not any(ev["type"] == "session.context.append" for ev in call.sent)
            s.job.set_result(None)
            note = await asyncio.wait_for(wait_event("session.context.append"), timeout=5)
        finally:
            await agent.close()
        return s, call, loop_names, note

    s, call, loop_names, note = asyncio.run(run())
    assert s.started == [("please open Safari", False)]
    assert note["content"][0]["text"] == "[Freefall note] Delegated task #7 ended (done): Safari is open"
    assert "delegation_item_id" not in note
    assert [ev["type"] for ev in call.sent] == ["delegation.context.append", "session.context.append"]
    assert "_audio" not in loop_names and "_frames" not in loop_names
    assert call.audio == []
