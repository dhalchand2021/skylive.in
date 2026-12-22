"""Exercise the MSS decoder with generated pixels and no desktop access."""

import threading
from types import SimpleNamespace

import mss
import pytest
from mss.screenshot import ScreenShot
from PIL import Image

from freefall.capture.backends import MSSBackend
from freefall.capture.gate import downscale
from freefall.types import DisplayGeometry


def _raw():
    return bytearray([1, 2, 3, 0, 4, 5, 6, 255, 7, 8, 9, 80, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21])


@pytest.mark.parametrize("max_edge", [3, 2])
def test_mss_reads_raw_pixels_without_retaining_the_capture_buffer(monkeypatch, max_edge):
    class Shot(ScreenShot):
        @property
        def bgra(self):
            pytest.fail("bgra copies the entire screen buffer")

    # Two rows with distinct color channels and unused fourth bytes.
    raw = _raw()
    shot = Shot.from_size(raw, 3, 2)
    expected = downscale(Image.frombytes("RGB", shot.size, bytes(raw), "raw", "BGRX"), max_edge)
    monkeypatch.setattr(mss, "MSS", lambda: SimpleNamespace(grab=lambda region: shot, close=lambda: None))

    image = MSSBackend().grab(DisplayGeometry(1, 0, 0, 3, 2, scale=1), max_edge)
    raw[:] = bytes(len(raw))  # A later grab can overwrite the buffer.
    assert image.mode == "RGB" and image.size == expected.size
    assert image.tobytes() == expected.tobytes()


def test_mss_reuses_one_instance_per_thread_and_closes_it(monkeypatch):
    shot = ScreenShot.from_size(_raw(), 3, 2)
    created = []
    closed = []
    grabs = []

    class FakeMSS:
        def __init__(self):
            created.append(self)

        def grab(self, region):
            grabs.append(region)
            return shot

        def close(self):
            closed.append(self)

    monkeypatch.setattr(mss, "MSS", FakeMSS)
    backend = MSSBackend()
    display = DisplayGeometry(1, 0, 0, 3, 2, scale=1)

    backend.grab(display, 3)
    backend.grab(display, 3)
    assert len(created) == 1, "the same thread reuses its mss instance"
    assert len(grabs) == 2

    # mss objects are thread-affine: another thread gets its own.
    errors = []

    def other_thread():
        try:
            backend.grab(display, 3)
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    thread = threading.Thread(target=other_thread)
    thread.start()
    thread.join()
    assert not errors
    assert len(created) == 2
    assert len(grabs) == 3

    backend.close()
    assert closed == [created[0]]
    backend.close()
    assert closed == [created[0]], "close is idempotent"
    backend.grab(display, 3)
    assert len(created) == 3, "a closed instance is not reused"


def test_a_failed_grab_drops_the_instance_so_the_next_grab_starts_fresh(monkeypatch):
    shot = ScreenShot.from_size(_raw(), 3, 2)
    created = []
    closed = []

    class FakeMSS:
        def __init__(self):
            created.append(self)
            self.broken = len(created) == 1

        def grab(self, region):
            if self.broken:
                raise mss.exception.ScreenShotError("display gone")
            return shot

        def close(self):
            closed.append(self)
            raise RuntimeError("a broken instance can fail to close too")

    monkeypatch.setattr(mss, "MSS", FakeMSS)
    backend = MSSBackend()
    display = DisplayGeometry(1, 0, 0, 3, 2, scale=1)

    with pytest.raises(mss.exception.ScreenShotError, match="display gone"):
        backend.grab(display, 3)
    assert closed == [created[0]], "the broken instance is closed"
    assert backend.grab(display, 3).size == (3, 2)
    assert len(created) == 2, "the next grab builds a new instance"


def test_capturer_closes_the_backend_on_the_capture_thread():
    from freefall.capture.capturer import Capturer

    grabbed = threading.Event()
    closed = threading.Event()
    threads = []

    class Backend:
        name = "fake"

        def grab(self, display, max_edge):
            threads.append(("grab", threading.current_thread().name))
            grabbed.set()
            return Image.new("RGB", (4, 4))

        def close(self):
            threads.append(("close", threading.current_thread().name))
            closed.set()

    capturer = Capturer(
        Backend(),
        DisplayGeometry(1, 0, 0, 4, 4, scale=1),
        SimpleNamespace(now=lambda: 0.0),
        fps=100,
    )
    capturer.start()
    try:
        assert grabbed.wait(2.0)
    finally:
        capturer.stop()
    assert closed.wait(2.0)
    assert threads[0][1] == "freefall-capture"
    assert threads[-1] == ("close", "freefall-capture")
