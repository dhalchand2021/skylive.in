import threading
from types import SimpleNamespace

from PIL import Image

from freefall.capture.capturer import Capturer
from freefall.clock import SessionClock
from freefall.types import DisplayGeometry


def make_capture():
    backend = SimpleNamespace(name="test", grab=lambda *_: Image.new("RGB", (8, 8)))
    return Capturer(backend, DisplayGeometry(0, 0, 0, 8, 8), SessionClock())


def test_stop_inside_frame_callback():
    cap = make_capture()
    done = threading.Event()

    def finish(frame):
        cap.stop()
        done.set()

    cap.on_frame = finish
    cap.start()
    try:
        assert done.wait(2)
        assert not cap.stats["errors"]
    finally:
        cap.stop()


def test_slow_stop_retains_worker_until_joined():
    cap = make_capture()
    worker = SimpleNamespace(join=lambda timeout: None, is_alive=lambda: True)
    cap._thread = worker
    cap.stop()
    cap.start()
    assert cap._thread is worker
    worker.is_alive = lambda: False
    cap.stop()
    assert cap._thread is None


def test_capture_can_restart():
    cap = make_capture()
    seen = threading.Event()

    def grab(*_):
        seen.set()
        return Image.new("RGB", (8, 8))

    cap.backend.grab = grab
    for _ in range(2):
        seen.clear()
        cap.start()
        try:
            assert seen.wait(2)
        finally:
            cap.stop()


def test_stop_during_grab_does_not_publish_pixels():
    cap = make_capture()
    done = threading.Event()

    def grab(*_):
        cap.stop()
        done.set()
        return Image.new("RGB", (8, 8))

    cap.backend.grab = grab
    cap.start()
    assert done.wait(2)
    cap.stop()
    assert cap.ring.newest() is None
    assert not cap.stats["errors"]


def test_stop_during_encode_discards_frame_and_preserves_restart():
    from unittest.mock import patch

    from freefall.capture.capturer import encode_jpeg

    cap = make_capture()
    cap.gate.heartbeat_s = 60
    encoded = threading.Event()
    release = threading.Event()
    delivered = threading.Event()
    cap.on_frame = lambda frame: delivered.set()

    def slow_encode(*args):
        jpeg = encode_jpeg(*args)
        encoded.set()
        if not release.wait(10):
            raise TimeoutError("encoder was not released")
        return jpeg

    with patch("freefall.capture.capturer.encode_jpeg", slow_encode):
        cap.start()
        worker = cap._thread
        try:
            assert encoded.wait(2)
            cap.stop()
            assert cap._thread is worker
        finally:
            release.set()
            worker.join(2)
        assert not worker.is_alive()
        assert cap.ring.newest() is None
        assert not delivered.is_set()
        assert cap.stats["kept"] == cap.stats["errors"] == 0

    cap.start()
    try:
        assert delivered.wait(2)
        assert cap.ring.newest() is not None
    finally:
        cap.stop()
