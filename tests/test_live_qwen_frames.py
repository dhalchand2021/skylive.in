"""Qwen Live image limits, with synthetic JPEGs and a recording socket."""

import asyncio
import base64
import json
import random
from dataclasses import replace
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from freefall.live.agent import LiveAgent
from freefall.live.qwen import QwenOmniBackend
from freefall.types import Frame


def screen(size=(1280, 720), *, busy=True):
    # A busy frame exceeds the wire limit even at the default capture size.
    im = Image.new("RGB", size, "blue")
    if busy:
        im.frombytes(random.Random(42).randbytes(3 * size[0] * size[1]))
    data = BytesIO()
    im.save(data, format="JPEG", quality=70)
    return Frame(data.getvalue(), *size, t=0, seq=1)


async def after_audio():
    backend = QwenOmniBackend(api_key="fake")
    backend._ws = AsyncMock()
    await backend.send_audio(bytes(960), 16000)
    return backend


class EndOfFrames(Exception):
    pass


async def pump(backend, frame, held=lambda f: None):
    ring = SimpleNamespace(newest=lambda: frame, wait_for=AsyncMock(side_effect=[frame, EndOfFrames]))
    session = SimpleNamespace(ring=ring, clock=SimpleNamespace(now=lambda: 1), frame_hold=held)
    agent = LiveAgent(session, backend, None, None)
    agent.last_act_t = 0.9
    try:
        await agent._frames()
    except EndOfFrames:
        pass
    return agent


def test_qwen_image_limit_applies_after_base64_and_preserves_coordinates():
    async def run():
        b = await after_audio()
        frame = screen()
        original = frame.jpeg
        assert len(frame.b64()) > 256_000
        agent = await pump(b, frame)
        event = json.loads(b._ws.send.await_args.args[0])
        assert event["type"] == "input_image_buffer.append"
        assert len(event["image"]) <= 256_000
        with Image.open(BytesIO(base64.b64decode(event["image"], validate=True))) as im:
            im.load()
            assert im.format == "JPEG" and im.size == (1280, 720)
        assert frame.jpeg is original
        assert agent.metrics.frames_sent == b.frames_sent == 1

    asyncio.run(run())


def test_qwen_small_frame_is_unchanged_and_does_not_inherit_the_openai_burst():
    async def run():
        b = await after_audio()
        frame = screen((32, 24), busy=False)
        agent = await pump(b, frame)
        assert json.loads(b._ws.send.await_args.args[0])["image"] == frame.b64()
        assert agent.frame_gap() == 1.0

    asyncio.run(run())


def test_qwen_skips_decoding_until_audio_and_for_oversized_dimensions(monkeypatch):
    async def run():
        b = QwenOmniBackend(api_key="fake")
        b._ws = AsyncMock()
        small = screen((32, 24), busy=False)
        large = screen((1920, 1081), busy=False)
        decode = Mock(wraps=Image.open)
        monkeypatch.setattr(Image, "open", decode)

        assert (await pump(b, small)).metrics.frames_skipped == 1
        await b.send_audio(bytes(960), 16000)
        assert (await pump(b, large)).metrics.frames_skipped == 1
        decode.assert_not_called()
        assert (await pump(b, small)).metrics.frames_sent == 1
        decode.assert_called_once()
        assert json.loads(b._ws.send.await_args.args[0])["image"] == small.b64()

    asyncio.run(run())


def test_qwen_rechecks_a_hold_after_encoding(monkeypatch):
    async def run():
        b = await after_audio()
        held = False
        real = asyncio.to_thread

        async def hold_during_encode(fn, *args, **kwargs):
            nonlocal held
            held = True
            return await real(fn, *args, **kwargs)

        monkeypatch.setattr(asyncio, "to_thread", hold_during_encode)
        agent = await pump(b, screen(), lambda f: ("paused", 0) if held else None)
        assert held and agent.metrics.frames_sent == b.frames_sent == 0
        b._ws.send.assert_awaited_once()

    asyncio.run(run())


def test_qwen_does_not_append_an_oversized_image_directly():
    async def run():
        b = await after_audio()
        assert not await b.send_frame(screen())
        assert not await b.send_frame(screen((1921, 1080), busy=False))
        assert not await b.send_frame(screen((1081, 1920), busy=False))
        assert b.frames_sent == 0
        b._ws.send.assert_awaited_once()

    asyncio.run(run())


def test_qwen_rechecks_the_original_frame_after_waiting_for_audio():
    async def run():
        b = await after_audio()
        frame = screen((32, 24), busy=False)
        old = False
        checked = asyncio.Event()

        def held(f):
            assert f is frame
            checked.set()
            return ("stale", 0) if old else None

        async with b._lock:
            pending = asyncio.create_task(pump(b, frame, held))
            await asyncio.wait_for(checked.wait(), timeout=2)
            old = True  # A pause and resume invalidated the queued frame.
        agent = await pending
        assert agent.metrics.frames_sent == b.frames_sent == 0
        assert agent.metrics.frames_skipped == 1
        b._ws.send.assert_awaited_once()

    asyncio.run(run())


def test_qwen_failed_encoding_is_paced_without_blocking_a_small_frame(monkeypatch):
    async def run():
        b = await after_audio()
        clock = SimpleNamespace(monotonic=Mock(return_value=10.0))
        monkeypatch.setattr("freefall.live.qwen.time", clock)
        encode = Mock(return_value=None)
        monkeypatch.setattr("freefall.live.qwen._fit_jpeg", encode)
        frame = screen()
        decode = Mock(wraps=Image.open)
        monkeypatch.setattr(Image, "open", decode)
        for _ in range(2):
            agent = await pump(b, frame)
            assert agent.metrics.frames_skipped == 1 and agent.metrics.frames_sent == 0
        encode.assert_called_once()
        decode.assert_called_once()
        agent = await pump(b, screen((32, 24), busy=False))
        assert agent.metrics.frames_sent == b.frames_sent == 1
        assert b._ws.send.await_count == 2
        clock.monotonic.return_value += 1
        await pump(b, frame)
        assert encode.call_count == 2
        assert decode.call_count == 3

    asyncio.run(run())


def test_qwen_encoder_error_skips_one_frame_and_keeps_the_socket_usable(monkeypatch):
    async def run():
        b = await after_audio()
        large = screen()
        small = screen((32, 24), busy=False)
        save = Mock(side_effect=OSError("JPEG encoder failed"))
        monkeypatch.setattr(Image.Image, "save", save)

        agent = await pump(b, large)
        save.assert_called_once()
        assert agent.metrics.frames_skipped == 1 and b.frames_sent == 0
        b._ws.send.assert_awaited_once()  # Audio only.

        await pump(b, small)
        assert b.frames_sent == 1
        assert json.loads(b._ws.send.await_args.args[0])["image"] == small.b64()

    asyncio.run(run())


def test_qwen_socket_errors_propagate():
    async def run():
        b = await after_audio()
        b._ws.send.side_effect = OSError("socket disconnected")
        with pytest.raises(OSError, match="socket disconnected"):
            await pump(b, screen((32, 24), busy=False))
        assert b.frames_sent == 0

    asyncio.run(run())


def test_qwen_base64_boundary_includes_padding():
    async def run():
        b = await after_audio()
        frame = screen((32, 24), busy=False)
        at_limit = replace(frame, jpeg=frame.jpeg.ljust(192_000, b"\0"))
        assert await b.send_frame(at_limit)
        assert len(json.loads(b._ws.send.await_args.args[0])["image"]) == 256_000
        assert not await b.send_frame(replace(at_limit, jpeg=at_limit.jpeg + b"\0"))
        assert b.frames_sent == 1

    asyncio.run(run())


def test_qwen_old_audio_write_cannot_enable_images_on_a_new_connection():
    async def run():
        b = QwenOmniBackend(api_key="fake")
        b._ws = AsyncMock()
        new = AsyncMock()
        b._ws.send.side_effect = lambda _: setattr(b, "_ws", new)
        await b.send_audio(bytes(960), 16000)
        assert not await b.send_frame(screen((32, 24), busy=False))
        new.send.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("reconnect", [False, True])
def test_qwen_queued_audio_stays_on_its_original_connection(monkeypatch, reconnect):
    from freefall.providers.base import ProviderError

    sockets = [AsyncMock(), AsyncMock()]
    monkeypatch.setattr("freefall.live.openai.connect", Mock(side_effect=sockets))

    async def run():
        b = QwenOmniBackend(api_key="fake")
        await b.connect("first", [])
        async with b._lock:
            queued = asyncio.create_task(b.send_audio(bytes(960), 16000))
            await asyncio.sleep(0)  # The old audio is waiting for the writer.
            await b.close()
            if reconnect:
                opening = asyncio.create_task(b.connect("second", []))
                await asyncio.sleep(0)
                assert b._ws is sockets[1].__aenter__.return_value
        if not reconnect:
            with pytest.raises(ProviderError, match="not connected"):
                await queued
            return

        await asyncio.gather(queued, opening)
        ws = sockets[1].__aenter__.return_value
        frame = screen((32, 24), busy=False)
        assert not await b.send_frame(frame)
        await b.send_audio(b"\x01\x00" * 480, 16000)
        assert await b.send_frame(frame)
        events = [json.loads(call.args[0]) for call in ws.send.await_args_list]
        assert [e["type"] for e in events] == [
            "session.update",
            "input_audio_buffer.append",
            "input_image_buffer.append",
        ]
        assert base64.b64decode(events[1]["audio"]) == b"\x01\x00" * 480
        await b.close()

    asyncio.run(run())
