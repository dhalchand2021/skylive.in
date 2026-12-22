import asyncio
import sys
from pathlib import Path

import pytest

from clients.windows.desktop.runtime import DesktopSession, Request, run_client, screen_point


def test_desktop_modes():
    assert Request("hi").demo
    for mode in ("background", "drive", "guide"):
        with pytest.raises(ValueError):
            Request("hi", mode=mode)
    with pytest.raises(ValueError):
        Request("hello", provider="ollama:model", mode="background")
    with pytest.raises(ValueError):
        Request(" ")
    with pytest.raises(ValueError):
        Request("hello", provider="ollama:model", mode="unknown")
    assert Request("hi", provider="ollama:model", mode="background", target="notepad").target == "notepad"


def test_companion_maps_cropped_frame():
    assert screen_point((300, 150), (600, 300), (-1300, 50, 1200, 600)) == (-700, 350)
    assert screen_point((601, 50), (600, 300), (0, 0, 600, 300)) is None


def test_desktop_confirmation_requires_a_reply():
    async def check():
        events = []
        spec = Request("hi")
        session = DesktopSession(spec.config(), request_spec=spec, notify=lambda k, v: events.append((k, v)))
        try:
            assert not await session.request("a", "confirm.request", 0, summary="Send?")
            assert events[0][0] == "confirm"
            assert events[1][0] == "dismiss"
            assert events[1][1].cancelled()
            prompt = asyncio.create_task(session.request("b", "confirm.request", 1, summary="Send?"))
            await asyncio.sleep(0)
            events[-1][1][1].set_result(True)
            assert await prompt
        finally:
            await session.close()

    asyncio.run(check())


def test_desktop_draws_in_private_app_coordinates():
    from freefall.types import Frame

    async def check():
        events = []
        spec = Request("show me", provider="ollama:model", mode="guide", target="notepad")
        session = DesktopSession(spec.config(), request_spec=spec, notify=lambda k, v: events.append((k, v)))
        try:
            frame = Frame(b"", 600, 300, 0, seq=17, meta={"region": [-1300, 50, 1200, 600]})
            session.ring.push(frame, seq=17)
            cmd = {"line": "arrow 300 150 400 200", "frame_seq": 17}
            assert await session.request("a", "computer.commands", 1, cmds=[cmd]) == {"ok": True}
            assert events == [("shape", ("arrow", (-700, 350), (-500, 450)))]
        finally:
            await session.close()

    asyncio.run(check())


@pytest.mark.skipif(sys.platform != "win32", reason="Windows executable")
def test_desktop_demo(tmp_path, monkeypatch):
    from brain_host import as_brain_host

    as_brain_host(monkeypatch, "windows")
    binary = Path("clients/target/debug/freefall-windows.exe")
    if not binary.exists():
        pytest.skip("build the Windows client first")
    events = []
    request = Request("hi")
    cfg = request.config()
    cfg.data_dir = str(tmp_path)
    asyncio.run(run_client(binary, request, cfg, lambda k, v: events.append((k, v))))
    assert any(k == "task.updated" and v["state"] == "done" for k, v in events)
    assert any(k == "target" for k, v in events)
    assert any(k == "say" and "dry run" in v["text"] for k, v in events)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop")
def test_panel_demo_and_stop(monkeypatch, tmp_path):
    from brain_host import as_brain_host

    as_brain_host(monkeypatch, "windows")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QEvent, QEventLoop, QSettings, QTimer
    from PySide6.QtWidgets import QApplication

    from clients.windows.desktop import window

    if not (window.ROOT / "clients/target/debug/freefall-windows.exe").exists():
        pytest.skip("build the Windows client first")
    monkeypatch.setattr(window, "preferences", lambda: QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat))
    monkeypatch.setattr(window.Panel, "shortcuts", lambda self: None)
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    panel = window.Panel()
    panel.show()
    panel.companion.clicked.emit()
    assert not panel.isVisible()
    panel.companion.clicked.emit()
    assert panel.isVisible()

    def run_demo(*, stop=False):
        # Keep Qt alive for other widget tests. A worker can finish before exec().
        loop = QEventLoop()
        panel.run_button.click()
        assert panel.run_button.text() == "Stop"
        panel.worker.finished.connect(loop.quit)
        if stop:
            panel.run_button.click()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(15000)
        loop.exec()
        if panel.worker is not None:
            panel.stop()
            panel.worker.wait(5000)
            app.processEvents()
            pytest.fail("The offline task did not complete in 15 seconds")

    run_demo()
    assert panel.status.text() == "Finished"
    assert "hello from Freefall" in panel.log.toPlainText()
    assert panel.run_button.isEnabled()
    run_demo(stop=True)
    assert panel.status.text() == "Stopped"
    assert panel.worker is None
    panel.poll.stop()
    panel.tray.hide()
    panel.hide()
    panel.companion.hide()
    panel.companion.deleteLater()
    panel.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
