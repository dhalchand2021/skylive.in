"""Desktop preferences and process boundaries without posting OS input."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall import windows_app as app


def test_request_keeps_untrusted_text_as_data():
    text = 'type 你好; $(echo example) & "quoted"'
    request = app.build_request(text, "fake:demo", "local", display=2)
    assert request == dict(type="start", text=text, provider="fake:demo", decider="local",
                          live=False, display=2, voice=False)


def test_blank_task_is_only_valid_for_microphone():
    with pytest.raises(ValueError, match="task"):
        app.build_request("  ", "fake:demo", "local")
    assert app.build_request("", "fake:demo", "local", voice=True)["voice"]


def test_preferences_only_persist_model_selection(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "settings_path", lambda: tmp_path / "settings" / "desktop.json")
    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-secret-do-not-persist")
    path = app.save_preferences("  fake:demo ", "local")
    assert json.loads(path.read_text()) == {"provider": "fake:demo", "decider": "local"}
    assert app._saved_preferences() == {"provider": "fake:demo", "decider": "local"}
    assert not path.with_suffix(".json.tmp").exists()


@pytest.mark.parametrize("contents", ["broken", "[]", '{"provider": 4, "key": "ignored"}'])
def test_broken_preferences_do_not_prevent_startup(tmp_path, monkeypatch, contents):
    path = tmp_path / "desktop.json"
    path.write_text(contents)
    monkeypatch.setattr(app, "settings_path", lambda: path)
    assert app._saved_preferences() == {}


def test_pythonw_selects_console_worker(tmp_path, monkeypatch):
    console = tmp_path / "python.exe"
    console.touch()
    monkeypatch.setattr(app.sys, "executable", str(tmp_path / "pythonw.exe"))
    assert app._python_console() == str(console)


def test_frozen_worker_must_be_bundled_next_to_desktop(tmp_path, monkeypatch):
    monkeypatch.setattr(app.sys, "frozen", True, raising=False)
    monkeypatch.setattr(app.sys, "executable", str(tmp_path / "Freefall.exe"))
    with pytest.raises(FileNotFoundError, match="FreefallWorker"):
        app.worker_command()
    (tmp_path / "FreefallWorker.exe").touch()
    assert app.worker_command() == [str(tmp_path / "FreefallWorker.exe")]


def test_environment_wins_over_stored_credential(monkeypatch):
    from freefall import windows_credentials

    monkeypatch.setenv("OPENAI_API_KEY", "synthetic-environment-key")
    monkeypatch.setattr(windows_credentials, "get_key", lambda name: pytest.fail("must prefer inherited key"))
    env = app.credential_environment("openai:test", "local")
    assert env["OPENAI_API_KEY"] == "synthetic-environment-key"
    assert env["PYTHONIOENCODING"] == "utf-8"


def test_saved_key_only_changes_child_environment(monkeypatch):
    import os
    from freefall import windows_credentials

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(windows_credentials, "get_key", lambda name: "synthetic-saved-key")
    env = app.credential_environment("openai:test", "local")
    assert env["OPENAI_API_KEY"] == "synthetic-saved-key"
    assert "OPENAI_API_KEY" not in os.environ


def test_initial_defaults_work_without_model_key(tmp_path, monkeypatch):
    from freefall.config import Config

    monkeypatch.setattr(app, "CONFIG_PATHS", [tmp_path / "not-present.toml"])
    monkeypatch.setattr(app, "_saved_preferences", lambda: {})
    monkeypatch.setattr(app, "load_config", lambda: Config())
    monkeypatch.delenv("FREEFALL_PROVIDER", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert app.initial_preferences() == ("fake:demo", "local")


def test_explicit_provider_stays_selected(tmp_path, monkeypatch):
    from freefall.config import Config

    config = tmp_path / "config.toml"
    config.write_text('provider = "openrouter:google/gemini-3.1-flash-lite"')
    monkeypatch.setattr(app, "CONFIG_PATHS", [config])
    monkeypatch.setattr(app, "_saved_preferences", lambda: {})
    monkeypatch.setattr(app, "load_config", lambda: Config())
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert app.initial_preferences()[0] == Config().provider
