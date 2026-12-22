"""The capture backend contract.

`make_backend` picks a backend for the platform and the capability set, and the
backends promise two things: a refused capture is a `CaptureError` rather than a
raw import or driver error, and every frame comes back as RGB at the size the
capturer asked for. These tests drive the selection with fake `mss` and
`ScreenCaptureKit` modules, so they run on any platform with no desktop access.
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from freefall.capture import backends
from freefall.capture.backends import CaptureError, MSSBackend, SCKBackend, make_backend
from freefall.capture.capturer import Capturer
from freefall.types import DisplayGeometry


# --------------------------------------------------------------------- fakes
class FakeShot:
    """The part of mss's ScreenShot the backend reads."""

    def __init__(self, image: Image.Image):
        self.size = image.size
        self.raw = image.tobytes("raw", "BGRX")


def install_mss(monkeypatch, *, image: Image.Image | None = None, error: Exception | None = None):
    """Install a fake mss module. `error` is raised from grab, like a refusal."""
    state = {"regions": []}

    class MSS:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def grab(self, region):
            state["regions"].append(region)
            if error is not None:
                raise error
            return FakeShot(image)

    monkeypatch.setitem(sys.modules, "mss", SimpleNamespace(MSS=MSS))
    return state


def install_sck(
    monkeypatch,
    *,
    image: Image.Image | None = None,
    content_error: str | None = None,
    with_manager: bool = True,
    apps: list[str] | None = None,
):
    """Install a fake ScreenCaptureKit module, or none at all for the missing case."""
    state: dict = {"filters": [], "configs": []}

    class Display:
        def __init__(self, display_id):
            self._id = display_id

        def displayID(self):
            return self._id

    class App:
        def __init__(self, bundle):
            self._bundle = bundle

        def bundleIdentifier(self):
            return self._bundle

    class ShareableContent:
        @staticmethod
        def getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(_, __, handler):
            content = (
                None
                if content_error
                else SimpleNamespace(
                    displays=lambda: [Display(1)],
                    applications=lambda: [App(b) for b in (apps or [])],
                )
            )
            handler(content, content_error)

    class Filter:
        def initWithDisplay_excludingApplications_exceptingWindows_(self, display, excluded, windows):
            state["filters"].append({"display": display, "excluded": excluded})
            return self

    class Alloc:
        def __init__(self, cls):
            self._cls = cls

        def alloc(self):
            return self._cls()

    class StreamConfiguration:
        def init(self):
            return self

        def setWidth_(self, w):
            state["configs"].append(("w", w))

        def setHeight_(self, h):
            state["configs"].append(("h", h))

        def setShowsCursor_(self, v):
            pass

        def setScalesToFit_(self, v):
            pass

    class ScreenshotManager:
        @staticmethod
        def captureImageWithFilter_configuration_completionHandler_(filt, cfg, handler):
            handler(object() if image is not None else None, "capture refused")

    module = SimpleNamespace(
        SCShareableContent=ShareableContent,
        SCContentFilter=SimpleNamespace(alloc=lambda: Filter()),
        SCStreamConfiguration=SimpleNamespace(alloc=lambda: StreamConfiguration()),
        SCContentFilterAlloc=Alloc,
    )
    if with_manager:
        module.SCScreenshotManager = ScreenshotManager
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", module)
    # The CGImage decoding is not the subject here: hand back a PIL image.
    monkeypatch.setattr(backends, "_cgimage_to_pil", lambda cg: image)
    return state


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


@pytest.fixture
def win(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")


def frame(size=(4, 3)) -> Image.Image:
    return Image.new("RGB", size, "white")


# ----------------------------------------------------------------- selection
def test_auto_prefers_screencapturekit_on_macos(mac, monkeypatch):
    install_sck(monkeypatch, image=frame())
    assert isinstance(make_backend("auto"), SCKBackend)


def test_auto_falls_back_to_mss_when_screencapturekit_is_not_installed(mac, monkeypatch):
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", None)  # import raises ImportError
    install_mss(monkeypatch, image=frame())
    assert isinstance(make_backend("auto"), MSSBackend)


def test_an_explicit_backend_is_not_replaced_by_another(mac, monkeypatch):
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", None)
    install_mss(monkeypatch, image=frame())
    with pytest.raises(CaptureError) as caught:
        make_backend("sck")
    assert "sck" in str(caught.value)


def test_windows_uses_mss(win, monkeypatch):
    install_mss(monkeypatch, image=frame())
    assert isinstance(make_backend("auto"), MSSBackend)


def test_windows_refuses_screencapturekit_by_name(win, monkeypatch):
    install_mss(monkeypatch, image=frame())
    with pytest.raises(CaptureError) as caught:
        make_backend("sck")
    assert "macOS" in str(caught.value)


def test_linux_refuses_screencapturekit_by_name(linux, monkeypatch):
    install_mss(monkeypatch, image=frame())
    with pytest.raises(CaptureError) as caught:
        make_backend("sck")
    assert "macOS" in str(caught.value)


def test_linux_uses_mss(linux, monkeypatch):
    install_mss(monkeypatch, image=frame())
    assert isinstance(make_backend("auto"), MSSBackend)


def test_an_unknown_backend_name_is_refused(linux, monkeypatch):
    install_mss(monkeypatch, image=frame())
    with pytest.raises(CaptureError) as caught:
        make_backend("ms")
    assert "ms" in str(caught.value)


def test_no_backend_at_all_names_every_one_it_tried(linux, monkeypatch):
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", None)
    monkeypatch.setitem(sys.modules, "mss", None)
    with pytest.raises(CaptureError) as caught:
        make_backend("auto")
    message = str(caught.value)
    assert "sck" in message and "mss" in message


# ------------------------------------------------------- excluded applications
def test_a_fallback_that_cannot_exclude_apps_is_refused_rather_than_silent(mac, monkeypatch):
    """mss captures the whole display. Falling back to it after the user asked
    for apps to be excluded would send those apps' pixels to the provider."""
    monkeypatch.setitem(sys.modules, "ScreenCaptureKit", None)
    install_mss(monkeypatch, image=frame())
    with pytest.raises(CaptureError) as caught:
        make_backend("auto", ["com.apple.keychainaccess"])
    message = str(caught.value)
    assert "com.apple.keychainaccess" in message


def test_mss_on_its_own_is_refused_when_apps_must_be_excluded(mac, monkeypatch):
    install_mss(monkeypatch, image=frame())
    with pytest.raises(CaptureError) as caught:
        make_backend("mss", ["com.apple.keychainaccess"])
    assert "com.apple.keychainaccess" in str(caught.value)


def test_screencapturekit_is_given_the_excluded_bundles(mac, monkeypatch):
    state = install_sck(monkeypatch, image=frame(), apps=["com.apple.keychainaccess", "com.apple.mail"])
    backend = make_backend("auto", ["com.apple.keychainaccess"])
    backend.grab(DisplayGeometry(1, 0, 0, 4, 3, scale=1), 1280)
    excluded = state["filters"][0]["excluded"]
    assert [app.bundleIdentifier() for app in excluded] == ["com.apple.keychainaccess"]


def test_windows_refuses_app_exclusions(win, monkeypatch):
    install_mss(monkeypatch, image=frame())
    with pytest.raises(CaptureError):
        make_backend("auto", ["com.example.app"])


# ------------------------------------------------------- a backend that cannot run
def test_screencapturekit_without_the_screenshot_api_is_not_selected(mac, monkeypatch):
    """macOS 13 has the module but not SCScreenshotManager (14+). Selecting it
    would fail on the first grab with an AttributeError."""
    install_sck(monkeypatch, image=frame(), with_manager=False)
    install_mss(monkeypatch, image=frame())
    assert isinstance(make_backend("auto"), MSSBackend)


def test_screencapturekit_without_the_screenshot_api_says_macos_14(mac, monkeypatch):
    install_sck(monkeypatch, image=frame(), with_manager=False)
    install_mss(monkeypatch, image=frame())
    with pytest.raises(CaptureError) as caught:
        make_backend("sck")
    assert "14" in str(caught.value)


def test_a_refused_screen_recording_permission_is_a_capture_error(mac, monkeypatch):
    install_sck(monkeypatch, image=frame(), content_error="not authorized")
    backend = make_backend("auto")
    with pytest.raises(CaptureError) as caught:
        backend.grab(DisplayGeometry(1, 0, 0, 4, 3, scale=1), 1280)
    assert "permission" in str(caught.value).lower() or "authorized" in str(caught.value).lower()


def test_an_mss_driver_error_is_a_capture_error(mac, monkeypatch):
    install_mss(monkeypatch, error=OSError("no display to capture"))
    backend = make_backend("mss")
    with pytest.raises(CaptureError) as caught:
        backend.grab(DisplayGeometry(1, 0, 0, 4, 3, scale=1), 1280)
    assert "no display to capture" in str(caught.value)


# --------------------------------------------------------------- frame contract
def test_the_capturer_rejects_a_frame_of_the_wrong_size():
    """mss clips a region that runs past the screen. The frame then covers less
    than the display the planner's coordinates are normalised against."""

    class Clipping:
        name = "clipping"

        def grab(self, display, max_edge):
            return Image.new("RGB", (4, 2), "white")  # display is 4x3

    capturer = Capturer(Clipping(), DisplayGeometry(1, 0, 0, 4, 3, scale=1), SimpleNamespace(now=lambda: 0.0))
    with pytest.raises(CaptureError) as caught:
        capturer.capture_once()
    assert "4x2" in str(caught.value) or "size" in str(caught.value)


def test_the_capturer_rejects_a_frame_that_is_not_rgb():
    class Grey:
        name = "grey"

        def grab(self, display, max_edge):
            return Image.new("L", (4, 3))

    capturer = Capturer(Grey(), DisplayGeometry(1, 0, 0, 4, 3, scale=1), SimpleNamespace(now=lambda: 0.0))
    with pytest.raises(CaptureError) as caught:
        capturer.capture_once()
    assert "RGB" in str(caught.value)


def test_the_capturer_accepts_a_frame_at_the_target_size():
    class Fine:
        name = "fine"

        def grab(self, display, max_edge):
            return Image.new("RGB", (4, 3), "white")

    capturer = Capturer(Fine(), DisplayGeometry(1, 0, 0, 4, 3, scale=1), SimpleNamespace(now=lambda: 0.0))
    frame_out = capturer.capture_once()
    assert frame_out is not None and (frame_out.width, frame_out.height) == (4, 3)


def test_a_retina_frame_is_measured_in_pixels():
    """On a Retina display the display is 4x3 points and 8x6 pixels, so a frame
    at the target size is 8x6."""

    class Retina:
        name = "retina"

        def grab(self, display, max_edge):
            return Image.new("RGB", (8, 6), "white")

    capturer = Capturer(Retina(), DisplayGeometry(1, 0, 0, 4, 3, scale=2), SimpleNamespace(now=lambda: 0.0))
    frame_out = capturer.capture_once()
    assert frame_out is not None and (frame_out.width, frame_out.height) == (8, 6)


# ------------------------------------------------------- how a failure is reported
def test_a_local_session_raises_the_capture_error(monkeypatch, tmp_path):
    """A machine with no capture backend must say so, not fail with a driver
    error the caller cannot name."""
    import asyncio

    from freefall.config import Config
    from freefall.server.session import Session

    monkeypatch.setattr(
        backends,
        "make_backend",
        lambda *a, **k: (_ for _ in ()).throw(CaptureError("no capture backend: sck: no module; mss: no module")),
    )
    cfg = Config(provider="fake:demo", decider="local", runs_dir=str(tmp_path), data_dir=str(tmp_path))
    session = Session(cfg)
    assert session.local
    with pytest.raises(CaptureError) as caught:
        asyncio.run(session.call("observe"))
    assert "no capture backend" in str(caught.value)


def test_the_control_channel_reports_the_capture_error_instead_of_a_generic_failure(monkeypatch, tmp_path):
    """Hub.control answers a local caller with {"error": ...}. A CaptureError
    used to land in the bare `except Exception` and come back as "control
    request failed", which says nothing about the missing backend."""
    import asyncio
    import json

    from freefall.config import Config
    from freefall.server import Hub
    from freefall.server.session import Session

    monkeypatch.setattr(
        backends,
        "make_backend",
        lambda *a, **k: (_ for _ in ()).throw(CaptureError("no capture backend: mss: No module named 'mss'")),
    )
    cfg = Config(provider="fake:demo", decider="local", runs_dir=str(tmp_path), data_dir=str(tmp_path))
    hub = Hub(cfg)
    hub.sessions.add(Session(cfg))

    class Writer:
        def __init__(self):
            self.data = b""

        def write(self, chunk):
            self.data += chunk

        async def drain(self):
            return None

        def close(self):
            return None

    async def run():
        reader = asyncio.StreamReader()
        reader.feed_data(json.dumps({"op": "observe"}).encode() + b"\n")
        writer = Writer()
        await hub.control(reader, writer)
        return json.loads(writer.data)

    answer = asyncio.run(run())
    assert answer["error"] == "no capture backend: mss: No module named 'mss'"
