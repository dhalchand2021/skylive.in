"""Dexter replies stay bound to the screen it read, through the real session.

The gateway and app only record/acknowledge commands. No desktop input.
"""

import asyncio
import json
from contextlib import asynccontextmanager

import msgpack
import pytest

from brain_host import as_brain_host
from freefall.point.dexter import DexterPointer
from freefall.point.wire import Rect
from freefall.safety import acting
from freefall.types import Frame
from test_frame_hold_recovery import finish
from test_frames_held import HELD
from test_pointer import H, W, FakeDexter, ScriptedPointer, brain_with, masked_jpeg, ring_with, rows
from test_server import client, frame
from ws_test_server import socket_dir, ws_endpoint


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr(acting, "lock_path", lambda: tmp_path / "acting.lock")


@asynccontextmanager
async def gateway(steps, before_reply, capture=None):
    fake = FakeDexter(steps, capture=capture)

    class Replies:
        """Run at the model's reply boundary, before it can reach the brain."""

        def __init__(self, socket):
            self.socket = socket

        def __aiter__(self):
            return self.socket.__aiter__()

        async def send(self, data):
            reply = msgpack.unpackb(data, raw=False)
            if reply["type"] == "actions":
                await before_reply(reply, self.socket)
            await self.socket.send(msgpack.packb(reply, use_bin_type=True))

    async def handler(socket):
        await fake.handler(Replies(socket))

    with socket_dir() as tmp:
        async with ws_endpoint(handler, tmp + "/dexter") as connect:
            yield fake, connect


async def point_session(monkeypatch, before_reply, *, entry="mcp", age=0, lines=None):
    async with client("background", target_app="FixtureApp") as (ws, s):
        s.ring.newest().t -= age
        first = True

        async def change(reply, socket):
            nonlocal first
            if first:
                first = False
                await before_reply(s, reply)

        steps = [(rows(0.5, 0.5, left=(1, 0, 0, 0)), None), (rows(0.5, 0.5), "complete")]
        async with gateway(steps, change, capture=Rect(0, 0, 128, 96)) as (_, connect):
            pointer = DexterPointer("ws://127.0.0.1:8770/ws", connect=connect, max_seconds=2)
            monkeypatch.setattr(s, "pointer", lambda: pointer)
            lines = lines or ['point "Click the Search button"']
            work = s.live_act(lines) if entry == "live" else s.call("act", lines=lines)
            commands, result = await finish(ws, asyncio.create_task(work))
        return commands, result


@pytest.mark.parametrize("entry", ["mcp", "live"])
@pytest.mark.parametrize("jpeg_during_hold", [False, True])
def test_a_pointer_reply_from_before_a_hold_cannot_use_the_recovered_frame(monkeypatch, entry, jpeg_during_hold):
    async def recover(s, reply):
        # No sleep or scheduler step: current flags are clear before the reply.
        await s.receive(json.dumps(dict(type="client.state", data=dict(frames_held=HELD))))
        if jpeg_during_hold:
            await s.receive(frame(18))
        await s.receive(json.dumps(dict(type="client.state", data={})))
        await s.receive(frame(19))

    commands, result = asyncio.run(point_session(monkeypatch, recover, entry=entry))
    assert commands == []
    assert any("held:" in line for line in result)


def test_a_pointer_reply_uses_the_existing_stale_target_check(monkeypatch):
    async def change(s, reply):
        await s.receive(frame(18, color="black"))

    commands, result = asyncio.run(point_session(monkeypatch, change, age=2))
    assert commands == []
    assert any("stale_target" in line for line in result)


def test_an_unchanged_heartbeat_preserves_the_pointer_reply_source_frame(monkeypatch):
    async def heartbeat(s, reply):
        await s.receive(frame(18))
        await s.receive(json.dumps(dict(type="media.frame.meta", data=dict(seq=18, display=7))))

    commands, result = asyncio.run(point_session(monkeypatch, heartbeat, age=2))
    assert [(c["line"], c["frame_seq"]) for c in commands] == [("click 64 48", 17)]
    assert "pointer done" in result[-1]


@pytest.mark.parametrize("entry", ["mcp", "live"])
def test_an_invalid_pointer_reply_also_stops_the_remaining_action_batch(monkeypatch, entry):
    async def unknown(s, reply):
        reply["read_frame_id"] -= 1

    commands, result = asyncio.run(
        point_session(
            monkeypatch,
            unknown,
            entry=entry,
            lines=['point "Click the Search button"', "click 20 20"],
        )
    )
    assert commands == [], result


@pytest.mark.parametrize("status", ["error", "stopped"])
def test_a_pointer_error_before_dispatch_also_stops_the_cli_plan(status):
    brain, backend, _ = brain_with(ScriptedPointer([], status=status), 'point "Click Search"\nclick 20 20\ndone "ok"\n')
    result = asyncio.run(brain.run("search"))
    assert backend.posted == []
    assert result.status == "stopped"


def test_each_pointer_reply_keeps_its_own_frame_even_while_commands_queue():
    async def run():
        ring = ring_with(masked_jpeg())
        original = ring.newest()
        commands = []
        release = asyncio.Event()

        async def dispatch(line, source):
            commands.append((line, source))
            if len(commands) == 1:
                await release.wait()
            return True

        count = 0

        async def change(reply, socket):
            nonlocal count
            count += 1
            if count == 2:
                # Both clicks were computed from frame 1. The first is still
                # waiting for its acknowledgement when a new JPEG arrives.
                ring.push(Frame(masked_jpeg(outside=True), W, H, 1.0))
            if count == 3:
                release.set()

        steps = [(rows(0.2, 0.2, left=(1, 0, 0, 0)), None), (rows(0.8, 0.8, left=(1, 0, 0, 0)), None)]
        steps.append((rows(0.8, 0.8), "complete"))
        async with gateway(steps, change) as (_, connect):
            pointer = DexterPointer("ws://127.0.0.1:8770/ws", connect=connect, max_seconds=2)
            result = await pointer.point("Click both buttons", frames=ring, dispatch=dispatch)
        assert result.status == "done"
        assert len(commands) == 2 and all(source is original for _, source in commands)
        assert ring.newest() is not original

    asyncio.run(run())


def test_the_server_can_read_a_later_observation_without_requesting_inference_again():
    async def run():
        ring = ring_with(masked_jpeg())
        commands = []

        async def dispatch(line, source):
            commands.append((line, source))
            return True

        first = True

        async def read_later(reply, socket):
            nonlocal first
            if not first:
                return
            first = False
            ring.push(Frame(masked_jpeg(outside=True), W, H, 1.0))
            # Dexter's take_call reads the newest available observation, which
            # can be later than the observation that set request_pending.
            later = msgpack.unpackb(await socket.recv(), raw=False)
            assert later["type"] == "obs" and later["request"] is False
            reply["read_frame_id"] = later["frame_id"]
            reply["first_frame_id"] = later["frame_id"] + 2

        steps = [(rows(0.5, 0.5, left=(1, 0, 0, 0)), None), (rows(0.5, 0.5), "complete")]
        async with gateway(steps, read_later) as (_, connect):
            pointer = DexterPointer("ws://127.0.0.1:8770/ws", connect=connect, max_seconds=2)
            result = await pointer.point("Click Search", frames=ring, dispatch=dispatch)
        assert result.status == "done"
        assert len(commands) == 1 and commands[0][1] is ring.newest()
        assert commands[0][1].seq == 2

    asyncio.run(run())


@pytest.mark.parametrize("bad_reply", ["unknown", "duplicate"])
def test_a_reply_for_an_unknown_or_already_used_observation_posts_no_new_command(bad_reply):
    async def run():
        commands = []

        async def dispatch(line, source):
            commands.append(line)
            return True

        async def change(reply, socket):
            if bad_reply == "unknown":
                reply["read_frame_id"] -= 1
            else:
                await socket.send(msgpack.packb(reply, use_bin_type=True))

        async with gateway([(rows(0.5, 0.5, left=(1, 0, 0, 0)), None)], change) as (_, connect):
            pointer = DexterPointer("ws://127.0.0.1:8770/ws", connect=connect, max_seconds=2)
            result = await pointer.point("Click Search", frames=ring_with(masked_jpeg()), dispatch=dispatch)
        assert result.status == "error" and "unknown or already used frame" in result.detail
        assert commands == ([] if bad_reply == "unknown" else ["click 200 150"])

    asyncio.run(run())


@pytest.mark.parametrize("changing", [False, True])
def test_source_history_has_a_byte_budget_without_recounting_the_same_frame(monkeypatch, changing):
    from freefall.point import dexter as dexter_module

    jpeg = masked_jpeg()
    monkeypatch.setattr(dexter_module, "FRAME_HISTORY_BYTES", len(jpeg) * 2, raising=False)

    async def run():
        ring = ring_with(jpeg)
        commands = []

        async def dispatch(line, source):
            commands.append((line, source))
            return True

        first = True

        async def wait_for_observations(reply, socket):
            nonlocal first
            if not first:
                return
            first = False
            for _ in range(3):
                if changing:
                    ring.push(Frame(jpeg, W, H, 1.0))
                later = msgpack.unpackb(await socket.recv(), raw=False)
                assert later["type"] == "obs" and later["request"] is False

        steps = [(rows(0.5, 0.5, left=(1, 0, 0, 0)), None), (rows(0.5, 0.5), "complete")]
        async with gateway(steps, wait_for_observations) as (_, connect):
            pointer = DexterPointer("ws://127.0.0.1:8770/ws", connect=connect, max_seconds=2)
            result = await pointer.point("Click Search", frames=ring, dispatch=dispatch)
        if changing:
            assert result.status == "error" and "unknown or already used frame" in result.detail
            assert commands == []
        else:
            assert result.status == "done" and len(commands) == 1

    asyncio.run(run())
