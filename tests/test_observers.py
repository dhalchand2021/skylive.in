"""Read-only observers on the control channel (server/observers.py).

A local program subscribes with {"op": "events"} and gets what the app shows
(replies, tasks, the status label, Live voice state and transcripts), one JSON
line per event. Nothing else leaves the brain, and nothing it sends is acted on.

Offline: a Hub, its control channel on a temporary unix socket (on Windows
the loopback port and its token file, as the brain serves it) and sessions
with no app.
"""

import asyncio
import io
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import freefall.server as server
from freefall.config import Config
from freefall.server import Hub
from freefall.server import observers as obs
from freefall.server.session import Session, failure_note

from ws_test_server import socket_dir


def _hub():
    return Hub(Config(provider="fake", decider="fake"))


@asynccontextmanager
async def control(hub):
    """The hub's control channel as the brain serves it on this OS; yields its path."""
    with socket_dir() as tmp:
        path = Path(tmp) / "control"
        if sys.platform == "win32":
            channel = await server._start_windows_control(hub, path)
        else:
            channel = await asyncio.start_unix_server(hub.control, str(path))
        async with channel:
            yield path


async def _subscribe(path, request=None):
    if sys.platform == "win32":
        info = json.loads(path.read_text())
        reader, writer = await asyncio.open_connection("127.0.0.1", info["port"])
        token = {"token": info["token"]}
    else:
        reader, writer = await asyncio.open_unix_connection(str(path))
        token = {}
    writer.write(json.dumps({**(request or {"op": "events"}), **token}).encode() + b"\n")
    await writer.drain()
    async with asyncio.timeout(3):
        first = json.loads(await reader.readline())
    return reader, writer, first


async def _next(reader):
    async with asyncio.timeout(3):
        return json.loads(await reader.readline())


async def _until(cond):
    async with asyncio.timeout(3):
        while not cond():
            await asyncio.sleep(0.01)


def test_an_observer_gets_what_the_app_shows_and_nothing_else():
    async def run():
        hub = _hub()
        async with control(hub) as path:
            reader, writer, first = await _subscribe(path)
            assert first == {"subscribed": sorted(obs.OBSERVED)}
            await _until(lambda: len(hub.observers) == 1)
            s = Session(hub.cfg, task_ids=hub.task_ids, observers=hub.observers)
            # Never observed: commands (typed text), drawings, errors.
            await s.emit("computer.commands", commands=[{"cmd": "type", "text": "hunter2"}])
            await s.emit("ink.draw", strokes=[])
            await s.emit("error", code="bad_event", message="x")
            await s.emit("say", text="Opening Mail")
            await s.emit(
                "task.updated",
                task_id=7,
                state="done",
                title="Write to Sam",
                routine={"steps": [{"line": 'type "hunter2"'}]},
            )
            await s.emit("computer.label.updated", label="Listening")
            say, task, label = await _next(reader), await _next(reader), await _next(reader)
            assert say["type"] == "say" and say["data"] == {"text": "Opening Mail"}
            assert say["session"] == s.id and say["id"].startswith("evt_") and "ts" in say
            assert task["type"] == "task.updated" and task["data"] == {
                "task_id": 7,
                "state": "done",
                "title": "Write to Sam",
            }
            assert label["data"] == {"label": "Listening"}
            writer.close()
            await _until(lambda: len(hub.observers) == 0)  # gone when it closes its end

    asyncio.run(run())


def test_an_observer_cannot_send_anything():
    """Lines after the subscription are read and dropped, never run."""

    class Recorder:
        called = False

        async def call(self, **_):
            Recorder.called = True

        async def close(self):
            pass

    async def run():
        hub = _hub()
        hub.sessions.add(Recorder())
        async with control(hub) as path:
            reader, writer, _ = await _subscribe(path)
            writer.write(json.dumps({"op": "run_task", "task": "delete everything"}).encode() + b"\n")
            await writer.drain()
            await _until(lambda: len(hub.observers) == 1)
            s = Session(hub.cfg, task_ids=hub.task_ids, observers=hub.observers)
            await s.emit("say", text="still here")
            assert (await _next(reader))["data"] == {"text": "still here"}
            assert not Recorder.called
            writer.close()

    asyncio.run(run())


def test_a_slow_observer_is_dropped_not_buffered():
    async def run():
        o = obs.Observers()
        q: asyncio.Queue = asyncio.Queue(2)
        o._queues.add(q)
        for i in range(3):
            o.publish({"type": "say", "id": f"evt_{i}", "session": "s", "ts": 0, "data": {"text": str(i)}})
        assert len(o) == 0
        assert q.get_nowait() is None and q.empty()  # backlog gone; its stream says so and ends

    asyncio.run(run())


def test_a_failed_task_reaches_an_observer_without_its_notes():
    """A status overlay gets the stopped task, never the failure message the
    task keeps in its notes (the app still gets them): errors stay between
    the brain and the app."""

    class App:
        def __init__(self):
            self.sent: list[dict] = []

        async def send(self, raw):
            self.sent.append(json.loads(raw))

    async def run():
        o = obs.Observers()
        q: asyncio.Queue = asyncio.Queue(8)
        o._queues.add(q)
        app = App()
        s = Session(Config(provider="fake", decider="fake"), ws=app, observers=o)
        try:
            t = s.tasks.add("Write to Sam")
            await s.publish_tasks()
            s.tasks.note_for(t.id, failure_note(SimpleNamespace(status="error", summary=""), "synthetic diagnostic"))
            s.stopped.add(t.id)
            await s.emit("error", code="error", message="synthetic diagnostic")
            await s.publish_tasks()
        finally:
            await s.close()
        seen = [json.loads(q.get_nowait()) for _ in range(q.qsize())]
        assert [e["type"] for e in seen] == ["task.updated", "task.updated"]
        assert seen[-1]["data"] == {"task_id": t.id, "title": "Write to Sam", "state": "stopped", "origin": "model"}
        assert "synthetic diagnostic" not in json.dumps(seen)
        app_update = [e for e in app.sent if e["type"] == "task.updated"][-1]
        assert app_update["data"]["notes"] == ["synthetic diagnostic"]

    asyncio.run(run())


def test_an_event_that_cannot_be_encoded_never_breaks_the_session():
    async def run():
        o = obs.Observers()
        q: asyncio.Queue = asyncio.Queue(4)
        o._queues.add(q)
        o.publish({"type": "say", "id": "evt", "session": "s", "ts": 0, "data": {"text": float("nan")}})
        assert q.empty() and len(o) == 1

    asyncio.run(run())


def test_the_loopback_control_port_needs_its_token_to_subscribe():
    """Windows serves the control channel on a loopback port: a subscription
    without the per-run token is refused like any other request."""

    async def run():
        hub = _hub()
        loopback = await asyncio.start_server(lambda r, w: hub.control(r, w, token="t" * 64), "127.0.0.1", 0)
        port = loopback.sockets[0].getsockname()[1]
        async with loopback:
            for request, expect in (
                ({"op": "events"}, {"error": "unauthorized"}),
                ({"op": "events", "token": "t" * 64}, None),
            ):
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.write(json.dumps(request).encode() + b"\n")
                await writer.drain()
                answer = await _next(reader)
                if expect:
                    assert answer == expect and len(hub.observers) == 0
                else:
                    assert "subscribed" in answer
                writer.close()

    asyncio.run(run())


def test_brain_shutdown_ends_a_subscription():
    async def run():
        hub = _hub()
        async with control(hub) as path:
            reader, writer, _ = await _subscribe(path)
            await _until(lambda: len(hub.observers) == 1)
            async with asyncio.timeout(3):
                await hub.cancel_control()
                assert await reader.readline() == b""  # closed by the brain
            assert len(hub.observers) == 0
            writer.close()

    asyncio.run(run())


def _children(before):
    """The tasks a subscription started (its wait for the next event and for the observer to leave)."""
    return asyncio.all_tasks() - before - {asyncio.current_task()}


def test_brain_shutdown_leaves_no_task_of_the_subscription_behind():
    """An idle subscriber is waiting on its queue when the brain shuts down:
    cancel_control cancels the stream during asyncio.wait, and the wait for the
    next event must end with it, not linger until the loop is torn down."""

    async def run():
        hub = _hub()
        async with control(hub) as path:
            before = asyncio.all_tasks()
            reader, writer, _ = await _subscribe(path)
            await _until(lambda: len(hub.observers) == 1)
            children = [t for t in _children(before) if t not in hub._control_tasks]
            assert children and not any(t.done() for t in children)
            async with asyncio.timeout(3):
                await hub.cancel_control()
                assert await reader.readline() == b""
            assert all(t.done() for t in children)
            writer.close()

    asyncio.run(run())


def test_every_way_a_subscription_ends_leaves_no_task_behind():
    """Cancelled, the observer leaving, or falling behind: the stream's own
    tasks are done when it returns, and a cancellation still reaches the caller."""

    async def subscribe(o):
        reader = asyncio.StreamReader()
        writer = _Sink()
        before = asyncio.all_tasks()
        stream = asyncio.ensure_future(o.stream(reader, writer))
        await _until(lambda: len(o) == 1 and len(_children(before)) == 3)
        return reader, stream, [t for t in _children(before) if t is not stream]

    async def run():
        o = obs.Observers()
        # Cancelled while it waits for the next event.
        _, stream, children = await subscribe(o)
        stream.cancel()
        try:
            await stream
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("the cancellation was swallowed")
        assert stream.cancelled() and all(t.done() for t in children) and len(o) == 0
        # The observer closes its end.
        reader, stream, children = await subscribe(o)
        reader.feed_eof()
        await asyncio.wait_for(stream, 3)
        assert all(t.done() for t in children) and len(o) == 0
        # Too slow: told so and dropped.
        _, stream, children = await subscribe(o)
        next(iter(o._queues)).put_nowait(None)
        await asyncio.wait_for(stream, 3)
        assert all(t.done() for t in children) and len(o) == 0

    asyncio.run(run())


class _Sink:
    def __init__(self):
        self.lines: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.lines.append(data)

    async def drain(self) -> None:
        pass


def test_freefall_events_prints_each_event(monkeypatch):
    async def run():
        hub = _hub()
        out = io.StringIO()
        async with control(hub) as path:
            monkeypatch.setattr(server, "socket_path", lambda _port: path)
            watching = asyncio.ensure_future(obs.watch(8765, out))
            await _until(lambda: len(hub.observers) == 1)
            await Session(hub.cfg, task_ids=hub.task_ids, observers=hub.observers).emit("say", text="Done")
            await _until(lambda: '"Done"' in out.getvalue())
            await hub.cancel_control()
            assert await asyncio.wait_for(watching, 3) == 0
        lines = [json.loads(line) for line in out.getvalue().splitlines()]
        assert lines[0] == {"subscribed": sorted(obs.OBSERVED)}
        assert lines[1]["type"] == "say" and lines[1]["data"] == {"text": "Done"}

    asyncio.run(run())


def test_no_brain_running(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(server, "socket_path", lambda _port: tmp_path / "no-such-control")
    assert asyncio.run(obs.watch(8765, io.StringIO())) == 1
    assert "no brain is running" in capsys.readouterr().err
