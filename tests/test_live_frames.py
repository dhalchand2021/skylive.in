"""Live frame gating, with synthetic inputs only."""

import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from freefall.capture.gate import encode_jpeg
from freefall.config import Config
from freefall.live import agent as live
from freefall.live.fake import FakeLiveBackend
from freefall.live.resolve import Resolver
from freefall.server.session import Session
from freefall.types import Frame


def session():
    return Session(Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture"))


def make_agent():
    s = session()
    return live.LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)


def pump(frames, *, crops=False, replies=None, idle_s=0):
    """One push per wake, None for a timeout. Leave the latest frame in the ring."""
    a = make_agent()
    ring = a.s.ring

    def wakes():
        for f in frames:
            a.backend.idle_s = idle_s if f is None else 0
            yield ring.push(f) if f is not None else None

    ring.wait_for = AsyncMock(side_effect=wakes())
    a.frame_gap = lambda: 0
    a.backend.prefers_crops = crops
    a.backend.send_frame = AsyncMock(side_effect=replies, return_value=True)
    with pytest.raises(StopAsyncIteration):
        asyncio.run(a._frames())
    return a, [c.args for c in a.backend.send_frame.await_args_list]


def test_exact_duplicates_avoid_decode_and_thumbnail_but_keep_fresh_keepalive(monkeypatch):
    jpeg = encode_jpeg(Image.new("RGB", (320, 160)))
    frames = [Frame(bytes(bytearray(jpeg)), 320, 160, i, meta={"captured": i}) for i in range(101)]
    opened = Mock(wraps=Image.open)
    thumbs = Mock(wraps=live._thumbnail)
    monkeypatch.setattr(Image, "open", opened)
    monkeypatch.setattr(live, "_thumbnail", thumbs)
    a, sent = pump([*frames, None], idle_s=61)
    assert opened.call_count == thumbs.call_count == 1
    assert sent == [(frames[0], ""), (frames[-1], "")]
    assert (sent[-1][0].seq, sent[-1][0].t, sent[-1][0].meta["captured"]) == (101, 100, 100)
    assert a.metrics.frames_skipped == 100 and a.summary()["frames_sent"] == 2


def test_rejected_full_and_crop_retry_and_only_accepted_source_is_cached(monkeypatch):
    screen = Image.new("RGB", (320, 160))
    base = encode_jpeg(screen)
    screen.paste("white", (64, 48, 96, 80))
    patch = encode_jpeg(screen)
    thumbs = Mock(wraps=live._thumbnail)
    monkeypatch.setattr(live, "_thumbnail", thumbs)
    frames = [Frame(j, 320, 160, t, changed=False) for t, j in enumerate([base, base, patch, patch, patch, base])]
    a, sent = pump(frames, crops=True, replies=[False, True, False, True, True])
    assert thumbs.call_count == 5  # one per non-duplicate, never re-thumbnail the prior screen
    assert [f.t for f, _ in sent] == [0, 1, 2, 3, 5]
    assert [bool(note) for _, note in sent] == [False, False, True, True, True]
    assert sent[2][0].meta["crop"] == sent[3][0].meta["crop"]
    assert sent[3][0].seq == 4
    assert a.summary()["crops_sent"] == 2 and a.metrics.frames_sent == 3 and a.metrics.frames_skipped == 1


def test_full_keepalive_after_rejected_crop_replaces_the_baseline():
    screen = Image.new("RGB", (320, 160))
    base = encode_jpeg(screen)
    screen.paste("white", (64, 48, 96, 80))
    patch = encode_jpeg(screen)
    frames = [Frame(j, 320, 160, t) for t, j in enumerate([base, patch, patch, base])]
    a, sent = pump([*frames[:2], None, *frames[2:]], crops=True, replies=[True, False, True, True], idle_s=61)
    assert [(f.seq, bool(note)) for f, note in sent] == [(1, False), (2, True), (2, False), (4, True)]
    assert a.metrics.frames_sent == 3 and a.metrics.crops_sent == 1 and a.metrics.frames_skipped == 1


def test_small_gated_differences_do_not_move_the_baseline():
    frames = [Frame(encode_jpeg(Image.new("RGB", (64, 64), (v, v, v))), 64, 64, t) for t, v in enumerate([0, 17, 34])]
    a, sent = pump(frames)
    assert sent == [(frames[0], ""), (frames[2], "")]
    assert a.metrics.frames_skipped == 1


def test_view_changes_require_a_full_frame_even_for_identical_pixels():
    jpeg = encode_jpeg(Image.new("RGB", (320, 160)))
    frames = [
        Frame(jpeg, 320, 160, 0, meta={"display": 1}),
        Frame(jpeg, 320, 160, 1, meta={"display": 2}),
        Frame(encode_jpeg(Image.new("RGB", (640, 320))), 640, 320, 2, meta={"display": 2}),
    ]
    _, sent = pump(frames, crops=True)
    assert sent == [(f, "") for f in frames]


def test_continuous_identical_captures_keep_the_idle_backend_alive(monkeypatch):
    async def run():
        a = make_agent()
        jpeg = encode_jpeg(Image.new("RGB", (320, 160)))
        opened = Mock(wraps=Image.open)
        monkeypatch.setattr(Image, "open", opened)
        ring = a.s.ring
        wait_for = ring.wait_for
        now = 0
        last_sent = 0
        sent = []

        async def next_capture(pred, *, timeout):
            nonlocal now
            if now > 66:
                raise StopAsyncIteration
            # Advance the simulated backend clock without a ring timeout.
            a.backend.idle_s = now - last_sent
            ring.push(Frame(jpeg, 320, 160, now))
            now += 2
            return await wait_for(pred, timeout=timeout)

        async def send(frame, note):
            nonlocal last_sent
            assert not note
            last_sent = frame.t
            sent.append(frame.t)
            return True

        ring.wait_for = next_capture
        a.frame_gap = lambda: 0
        a.backend.send_frame = send
        with pytest.raises(StopAsyncIteration):
            await a._frames()
        assert sent == [0, 62]
        assert a.metrics.frames_skipped == 32
        assert opened.call_count == 1

    asyncio.run(run())


@pytest.mark.parametrize("change", ["reconnect", "region", "scale"])
def test_view_reset_retries_rejected_full_frame(change):
    a = make_agent()
    jpeg = encode_jpeg(Image.new("RGB", (320, 160)))
    ring = a.s.ring
    initial = {"region": [0, 0, 320, 160], "scale": 1}
    updated = dict(initial)
    if change == "region":
        updated["region"] = [40, 0, 320, 160]
    elif change == "scale":
        updated["scale"] = 2

    def captures():
        for t in range(4):
            a.backend.reconnects = int(change == "reconnect" and t > 0)
            yield ring.push(Frame(jpeg, 320, 160, t, meta=initial if t == 0 else updated))

    ring.wait_for = AsyncMock(side_effect=captures())
    a.frame_gap = lambda: 0
    a.backend.prefers_crops = True
    a.backend.send_frame = AsyncMock(side_effect=[True, False, True])
    with pytest.raises(StopAsyncIteration):
        asyncio.run(a._frames())
    assert [(f.t, note) for f, note in (c.args for c in a.backend.send_frame.await_args_list)] == [
        (0, ""),
        (1, ""),
        (2, ""),
    ]
