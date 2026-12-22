"""The Windows preference editor can be exercised without real preferences or credentials."""

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows credential store")


@pytest.fixture
def settings_ui(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication

    from clients.windows.desktop import settings

    app = QApplication.instance() or QApplication([])
    prefs = QSettings(str(tmp_path / "prefs.ini"), QSettings.IniFormat)
    monkeypatch.setattr(settings, "preferences", lambda: prefs)
    monkeypatch.setattr(settings, "read_key", lambda vendor: "")
    monkeypatch.setattr(settings, "load_config", lambda: settings.Config(data_dir=str(tmp_path)))
    monkeypatch.setattr(settings, "exclude_window", lambda window: None)
    yield app, settings, prefs


@pytest.mark.parametrize("dark", [False, True])
def test_grouped_settings(settings_ui, dark):
    from PySide6.QtCore import QEvent

    app, settings, prefs = settings_ui
    dialog = settings.Settings(None, "notepad", dark=dark)
    dialog.show()
    app.processEvents()
    assert dialog.width() == 700 and dialog.height() == 520
    dialog.model.setCurrentText("gemini:custom")
    assert dialog.vendor.currentText() == "gemini"
    for control in (dialog.stt, dialog.note, dialog.memory):
        index = next(i for i in range(dialog.tabs.count()) if dialog.tabs.widget(i).isAncestorOf(control))
        dialog.sidebar.setCurrentRow(index)
        assert control.isVisible()
        assert dialog.tabs.currentIndex() == index
    dialog.speak.click()
    dialog.memory.setPlainText("Prefer keyboard shortcuts")
    dialog.save()
    assert prefs.value("speak", type=bool)
    assert prefs.value("provider") == "gemini:custom"
    assert prefs.value("memory") == "Prefer keyboard shortcuts"
    dialog.deleteLater()
    app.sendPostedEvents(None, QEvent.DeferredDelete)


def test_credentials_only_go_to_windows(settings_ui, monkeypatch):
    _, settings, prefs = settings_ui
    writes = []
    monkeypatch.setattr(settings.win32cred, "CredWrite", lambda data, flags: writes.append(data))
    settings.store_key("openai", " example ")
    assert writes[0]["CredentialBlob"] == b"example"
    assert not prefs.allKeys()
    with pytest.raises(ValueError):
        settings.store_key("other", "example")
    with pytest.raises(ValueError):
        settings.store_key("openai", "  ")
