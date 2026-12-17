"""An identical screen heartbeat is a fresh observation of the same pixels."""

import asyncio
import json
import struct
import threading
from unittest.mock import patch

import pytest
from PIL import Image

from freefall.capture import encode_jpeg
from freefall.config import Config
from freefall.privacy import FrameGuard
from freefall.server.session import HEADER, Session


@pytest.fixture
def session():
    s = Session(Config(log_sessions=False))
    try:
        yield s
    finally:
        s.tasks.close()


def packet(seq, jpeg):
    return HEADER.pack(1, seq / 4, seq) + jpeg


def bundled_packet(seq, jpeg, ts=None, **meta):
    body = {"seq": seq, "width": 160, "height": 90, "display": 2, "scale": 2.0, "changed_rect": [], **meta}
    data = json.dumps(body, separators=(",", ":")).encode()
    return HEADER.pack(4, seq / 4 if ts is None else ts, seq) + struct.pack(">I", len(data)) + data + jpeg


def test_heartbeat_reuses_only_the_jpeg(session):
    jpeg = encode_jpeg(Image.new("RGB", (160, 90), "blue"))
    with (
        patch.object(session.clock, "now", side_effect=[10.0, 11.0]),
        patch.object(Image, "open", wraps=Image.open) as decode,
    ):
        session.media(packet(1, jpeg))
        session.media(packet(2, jpeg))
    assert decode.call_count == 1

    meta = {"seq": 2, "display": 3, "changed_rect": []}
    asyncio.run(session.receive(json.dumps({"type": "media.frame.meta", "data": meta})))
    first, latest = session.ring.latest(2)
    assert (first.seq, first.t, first.changed) == (1, 10.0, True)
    assert (latest.seq, latest.t, latest.changed) == (2, 11.0, False)
    assert (latest.width, latest.height) == (160, 90)
    assert latest.jpeg is first.jpeg and latest.jpeg == jpeg
    assert first.meta == {"client_ts": 0.25, "display": 0}
    assert latest.meta == {"client_ts": 0.5, "display": 3, "changed_rect": [], "meta_received": True}
    assert (session.ring.changes, session.ring.last_changed_t) == (1, 10.0)


def test_only_consecutive_exact_matches_reuse_validation(session):
    jpeg = encode_jpeg(Image.new("RGB", (32, 32)))
    # A different JPEG comment can leave both the length and pixels unchanged.
    a = jpeg[:2] + b"\xff\xfe\x00\x03a" + jpeg[2:]
    b = jpeg[:2] + b"\xff\xfe\x00\x03b" + jpeg[2:]
    with patch.object(Image, "open", wraps=Image.open) as decode:
        for seq, data in enumerate((a, a, b, a), 1):
            session.media(packet(seq, data))
    assert decode.call_count == 3
    assert [f.changed for f in session.ring.latest(4)] == [True, False, True, True]
    with pytest.raises(OSError):
        session.media(packet(5, a[:-5]))
    assert session.ring.seq == 4


def test_heartbeat_still_checks_header_and_current_privacy_mask(session):
    jpeg = encode_jpeg(Image.new("RGB", (80, 60), "white"))
    session.media(packet(1, jpeg))
    with pytest.raises(ValueError, match="sequence"):
        session.media(packet(1, jpeg))
    with pytest.raises(ValueError, match="timestamp"):
        session.media(HEADER.pack(1, float("nan"), 2) + jpeg)

    session.frame_guard = FrameGuard([[0, 0, 10, 10]])
    session.media(packet(2, jpeg))
    assert session.frame_guard.tripped and session.frame_guard.blocked == 1
    assert session.ring.seq == 1


def test_bundled_frame_metadata_arrives_with_the_pixels(session):
    jpeg = encode_jpeg(Image.new("RGB", (160, 90), "blue"))
    session.media(bundled_packet(1, jpeg, captured=0.2, region=[1.0, 2.0, 3.0, 4.0], windows=2))
    f = session.ring.newest()
    assert f.meta == {
        "client_ts": 0.25,
        "display": 2,
        "scale": 2.0,
        "changed_rect": [],
        "region": [1.0, 2.0, 3.0, 4.0],
        "windows": 2,
        "captured": 0.2,
        "meta_received": True,
    }


def test_bundled_frame_ignores_a_capture_time_after_its_ts(session):
    jpeg = encode_jpeg(Image.new("RGB", (160, 90), "blue"))
    session.media(bundled_packet(1, jpeg, ts=0.5, captured=0.6))
    f = session.ring.newest()
    assert "captured" not in f.meta and f.meta["meta_received"] is True


@pytest.mark.parametrize(
    "raw",
    [
        HEADER.pack(4, 0.5, 1) + b"\x00\x00",  # no length
        HEADER.pack(4, 0.5, 1) + struct.pack(">I", 99) + b"{}",  # length past the payload
        HEADER.pack(4, 0.5, 1) + struct.pack(">I", 1) + b"{" + b"\xff\xd8",  # unreadable JSON
        HEADER.pack(4, 0.5, 1) + struct.pack(">I", 2) + b"[]" + b"\xff\xd8",  # not an object
        HEADER.pack(4, 0.5, 1) + struct.pack(">I", 13) + b'{"seq":2}\n\nx' + b"\xff\xd8",  # seq mismatch
        HEADER.pack(4, 0.5, 1) + struct.pack(">I", 18) + b'{"seq":1,"display":"x"}' + b"\xff\xd8",  # bad display
    ],
)
def test_a_malformed_bundled_frame_is_refused_before_the_ring(session, raw):
    with pytest.raises(ValueError, match="invalid frame metadata"):
        session.media(raw)
    assert session.ring.seq == 0 and session.ring.newest() is None


def test_bundled_heartbeat_reuses_the_jpeg_but_takes_new_metadata(session):
    jpeg = encode_jpeg(Image.new("RGB", (160, 90), "blue"))
    with patch.object(Image, "open", wraps=Image.open) as decode:
        session.media(bundled_packet(1, jpeg, display=1))
        session.media(bundled_packet(2, jpeg, display=3, changed_rect=[]))
    assert decode.call_count == 1
    first, latest = session.ring.latest(2)
    assert latest.jpeg == jpeg and not latest.changed
    assert latest.meta["display"] == 3 and latest.meta["changed_rect"] == [] and latest.meta["meta_received"] is True


def test_receive_decodes_a_bundled_frame_on_a_worker_thread(session):
    jpeg = encode_jpeg(Image.new("RGB", (40, 30), "red"))
    threads = []
    real = Image.open

    def recording(*args, **kwargs):
        threads.append(threading.get_ident())
        return real(*args, **kwargs)

    with patch.object(Image, "open", side_effect=recording):
        asyncio.run(session.receive(bundled_packet(1, jpeg, captured=0.2)))
    assert threads and threads[0] != threading.get_ident()
    f = session.ring.newest()
    assert (f.seq, f.width, f.height) == (1, 40, 30)
    assert f.meta["captured"] == 0.2 and f.meta["meta_received"] is True


def test_receive_decodes_a_fresh_frame_on_a_worker_thread(session):
    jpeg = encode_jpeg(Image.new("RGB", (40, 30), "red"))
    threads = []
    real = Image.open

    def recording(*args, **kwargs):
        threads.append(threading.get_ident())
        return real(*args, **kwargs)

    with patch.object(Image, "open", side_effect=recording):
        asyncio.run(session.receive(packet(1, jpeg)))
    assert threads and threads[0] != threading.get_ident()  # the loop runs on this thread
    f = session.ring.newest()
    assert (f.seq, f.width, f.height) == (1, 40, 30) and f.changed


def test_receive_heartbeat_decodes_once_and_stays_on_the_loop(session):
    jpeg = encode_jpeg(Image.new("RGB", (40, 30), "blue"))
    threads = []
    real = Image.open

    def recording(*args, **kwargs):
        threads.append(threading.get_ident())
        return real(*args, **kwargs)

    with patch.object(Image, "open", side_effect=recording):
        asyncio.run(session.receive(packet(1, jpeg)))
        asyncio.run(session.receive(packet(2, jpeg)))
    assert len(threads) == 1
    assert [f.changed for f in session.ring.latest(2)] == [True, False]
    assert session.ring.seq == 2


def test_receive_refuses_a_bad_frame_without_touching_the_ring(session):
    jpeg = encode_jpeg(Image.new("RGB", (40, 30), "green"))
    with pytest.raises(OSError):
        asyncio.run(session.receive(packet(1, jpeg[:-5])))
    with pytest.raises(ValueError, match="timestamp"):
        asyncio.run(session.receive(HEADER.pack(1, float("nan"), 2) + jpeg))
    assert session.ring.seq == 0 and session.ring.newest() is None


def test_dropped_jpeg_is_not_reused(session):
    jpeg = encode_jpeg(Image.new("RGB", (80, 60)))
    # The guard has not learned this window size yet.
    session.frame_guard = FrameGuard([])
    session.media(packet(1, jpeg))
    assert session.frame_guard.held == 1 and session.ring.newest() is None
    session.frame_guard = None
    with patch.object(Image, "open", wraps=Image.open) as decode:
        session.media(packet(2, jpeg))
    assert decode.call_count == 1
    assert session.ring.newest().changed
