"""Desktop preferences and process boundaries without posting OS input."""
import json
import io
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall import windows_app as app
from freefall import windows_desktop_ui as ui


def test_request_keeps_untrusted_text_as_data():
    text = 'type 你好; $(echo example) & "quoted"'
    request = app.build_request(text, "fake:demo", "local", display=2)
    assert request == dict(type="start", text=text, provider="fake:demo", decider="local",
                          live=False, display=2, voice=False, mode="dry-run", capture="screen",
                          target=None, drive_consent=False, realtime=False, speech=False, keep_alive=True,
                          live_provider="", speech_voice="system", tts_voice="", speech_rate=0.5,
                          confirmations=True, pointer_tolerance="standard")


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


@pytest.mark.parametrize("mode,target", [("dry-run", None), ("guide", None), ("background", "notepad")])
def test_mode_requests_keep_a_session_alive(mode, target):
    request = app.build_request("Help", "openai:test", "local", mode=mode, target=target, speech=True)
    assert request["mode"] == mode
    assert request["target"] == target
    assert request["keep_alive"] and request["speech"]
    assert not request["drive_consent"]


def test_drive_requires_consent_but_legacy_live_remains_supported():
    with pytest.raises(ValueError, match="Allow"):
        app.build_request("Help", "openai:test", "local", mode="drive")
    assert app.build_request("Help", "openai:test", "local", live=True)["drive_consent"]
    request = app.build_request("Help", "openai:test", "local", mode="drive", drive_consent=True)
    assert request["mode"] == "drive" and request["live"]


@pytest.mark.parametrize("options", [dict(capture="app"), dict(mode="background"), dict(mode="unknown"),
                                     dict(capture="unknown"), dict(display=True), dict(display=0), dict(target=False)])
def test_request_rejects_invalid_capture_choices(options):
    with pytest.raises(ValueError):
        app.build_request("Help", "openai:test", "local", **options)


def test_private_capture_and_realtime_request():
    request = app.build_request("", "openai:test", "local", capture="app", target=" 42 ", realtime=True)
    assert request["target"] == 42
    assert request["voice"] and request["realtime"]


def test_extended_preferences_exclude_keys_and_consent(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "settings_path", lambda: tmp_path / "desktop.json")
    path = app.save_preferences("openai:test", "local", mode="drive", capture="app", target="notepad.exe",
                                display=2, voice=True, realtime=False, speech=True, show_hotkey="Ctrl+Alt+F10",
                                ptt_hotkey="F8", live_provider="openai-realtime:test", speech_voice="openai",
                                tts_voice="coral", speech_rate=0.7, confirmations=False,
                                pointer_tolerance="assistive", key="fixture-secret", drive_consent=True,
                                arbitrary="ignored")
    saved = app._saved_preferences()
    assert saved["mode"] == "drive" and saved["capture"] == "app" and saved["speech"]
    assert saved["show_hotkey"] == "Ctrl+Alt+F10"
    assert saved["live_provider"] == "openai-realtime:test" and saved["speech_voice"] == "openai"
    assert saved["tts_voice"] == "coral" and saved["speech_rate"] == 0.7
    assert saved["confirmations"] is False and saved["pointer_tolerance"] == "assistive"
    assert not {"key", "drive_consent", "arbitrary"} & saved.keys()
    assert "fixture-secret" not in path.read_text()


def test_preference_types_are_not_coerced(tmp_path, monkeypatch):
    path = tmp_path / "desktop.json"
    path.write_text(json.dumps(dict(voice="false", realtime=1, mode="bad", display=True,
                                    target=False, ptt_hotkey="not a key")))
    monkeypatch.setattr(app, "settings_path", lambda: path)
    assert app._saved_preferences() == {}


def test_model_profiles_round_trip_and_keep_only_non_secret_fields(tmp_path):
    from freefall.windows_model_profiles import load_profiles, remove, save_profiles, set_default, upsert

    path = tmp_path / "desktop-models.json"
    profiles = upsert({"profiles": [], "default": ""}, "Cloud", "openrouter:google/gemini-3.1-flash-lite")
    profiles = upsert(profiles, "Local", "ollama:llama3")
    profiles = set_default(profiles, "Local")
    stored = save_profiles(path, {**profiles, "key": "synthetic-secret"})
    assert stored == load_profiles(path)
    assert stored["default"] == "Local"
    assert {p["spec"] for p in stored["profiles"]} == {"openrouter:google/gemini-3.1-flash-lite", "ollama:llama3"}
    assert "synthetic-secret" not in path.read_text(encoding="utf-8")
    assert remove(stored, "Local")["default"] == ""


def test_model_profile_replace_preserves_default_and_allows_case_only_rename():
    from freefall.windows_model_profiles import replace_profile

    profiles = {"profiles": [{"name": "Cloud", "spec": "fake:demo", "enabled": True}], "default": "Cloud"}
    replaced = replace_profile(profiles, "Cloud", "cloud", "fake:updated")
    assert replaced == {"profiles": [{"name": "cloud", "spec": "fake:updated", "enabled": True}], "default": "cloud"}


def test_broken_model_profiles_report_an_error_without_blocking_startup(tmp_path):
    from freefall.windows_model_profiles import load_profiles_with_error

    data, error = load_profiles_with_error(tmp_path / "desktop-models.json")
    assert data == {"profiles": [], "default": ""} and error is None
    path = tmp_path / "desktop-models.json"
    path.write_text("{broken", encoding="utf-8")
    data, error = load_profiles_with_error(path)
    assert data == {"profiles": [], "default": ""} and error


@pytest.mark.parametrize("name,spec", [("", "openai:gpt"), ("x", "unknown:model"), ("x", "openai:"),
                                         ("x", "chatgpt:" )])
def test_model_profile_validation(name, spec):
    from freefall.windows_model_profiles import validate_profile

    if spec == "chatgpt:":
        assert validate_profile(name, spec) == ("x", "chatgpt:")
    else:
        with pytest.raises(ValueError):
            validate_profile(name, spec)


def test_profile_test_uses_worker_credential_resolution_without_persisting_keys(monkeypatch):
    from freefall.providers.base import Message

    calls = []

    class FakeProvider:
        name = "fake:demo"

        async def stream(self, messages, **kwargs):
            calls.append((messages, kwargs))
            yield "OK"

    monkeypatch.setattr(app, "credential_environment", lambda *args, **kwargs: {"OPENAI_API_KEY": "synthetic-profile-key"})
    from freefall import providers
    monkeypatch.setattr(providers, "get_provider", lambda spec, config: FakeProvider())
    monkeypatch.setattr(app, "load_config", lambda: __import__("freefall.config", fromlist=["Config"]).Config())
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert app.test_model_connection("fake:demo") == "Connection successful: fake:demo"
    assert calls[0][0] == [Message("user", "Reply with OK.")]
    assert calls[0][1]["max_tokens"] == 64
    assert "OPENAI_API_KEY" not in __import__("os").environ


def test_profile_test_timeout_closes_stream_and_restores_environment(monkeypatch):
    class FakeStream:
        closed = False

        def __aiter__(self):
            return self

        async def __anext__(self):
            await asyncio.Event().wait()

        async def aclose(self):
            self.closed = True

    stream = FakeStream()

    class FakeProvider:
        name = "fake:demo"

        def stream(self, messages, **kwargs):
            return stream

    monkeypatch.setattr(app, "credential_environment", lambda *args, **kwargs: {"OPENAI_API_KEY": "temporary"})
    from freefall import providers
    monkeypatch.setattr(providers, "get_provider", lambda spec, config: FakeProvider())
    monkeypatch.setattr(app, "load_config", lambda: __import__("freefall.config", fromlist=["Config"]).Config())
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="timed out after 0.01 seconds"):
        app.test_model_connection("fake:demo", timeout_s=0.01)
    assert stream.closed
    assert "OPENAI_API_KEY" not in __import__("os").environ


def test_profile_manager_actions_follow_selection_and_show_active_default(desktop):
    from freefall.windows_model_profiles import upsert

    actions = desktop.profile_action_buttons
    assert str(actions["add"]["state"]) == "normal"
    assert all(str(actions[key]["state"]) == "disabled" for key in ("edit", "test", "default", "toggle", "delete"))
    assert str(desktop.quick_profile["state"]) == "disabled"
    assert desktop.quick_profile.get() == "fake:demo"

    desktop._store_profiles(upsert(desktop._model_profiles, "Demo", "fake:demo"))
    assert str(desktop.quick_profile["state"]) == "readonly"
    desktop.profile_tree.selection_set("Demo")
    desktop._profile_selected()

    assert all(str(actions[key]["state"]) == "normal" for key in ("edit", "test", "default", "toggle", "delete"))
    assert actions["toggle"]["text"] == "Disable"
    assert "Active" in desktop.profile_status.get()
    assert "Active" in desktop.profile_tree.set("Demo", "state")

    desktop._profile_default()
    assert desktop._model_profiles["default"] == "Demo"
    assert str(actions["default"]["state"]) == "disabled"
    assert "Default" in desktop.profile_status.get()


def test_default_action_reenables_for_another_enabled_profile(desktop):
    from freefall.windows_model_profiles import set_default, upsert

    profiles = upsert(desktop._model_profiles, "Primary", "openai:primary")
    profiles = upsert(profiles, "Secondary", "ollama:secondary")
    desktop._store_profiles(set_default(profiles, "Primary"))

    desktop.profile_tree.selection_set("Primary")
    desktop._profile_selected()
    assert str(desktop.profile_action_buttons["default"]["state"]) == "disabled"

    desktop.profile_tree.selection_set("Secondary")
    desktop._profile_selected()
    assert str(desktop.profile_action_buttons["default"]["state"]) == "normal"


def test_profile_editor_uses_separate_provider_and_model_fields(desktop):
    from tkinter import ttk

    desktop._profile_dialog()
    dialog = next(widget for widget in desktop.root.winfo_children() if isinstance(widget, ui.tk.Toplevel))
    body = dialog.winfo_children()[0]
    fields = {
        int(widget.grid_info()["row"]): widget
        for widget in body.winfo_children()
        if widget.winfo_class() in {"TEntry", "TCombobox"}
    }
    name_field, provider_field, model_field = fields[0], fields[1], fields[2]
    name_field.insert(0, "OpenRouter sample")
    provider_field.set("openrouter")
    model_field.delete(0, "end")
    model_field.insert(0, "anthropic/claude-example")

    button_frame = next(widget for widget in body.winfo_children() if isinstance(widget, ttk.Frame))
    save_button = next(widget for widget in button_frame.winfo_children() if widget.cget("text") == "Save profile")
    save_button.invoke()

    saved = next(item for item in desktop._model_profiles["profiles"] if item["name"] == "OpenRouter sample")
    assert saved["spec"] == "openrouter:anthropic/claude-example"
    assert not dialog.winfo_exists()


def test_editing_active_default_profile_keeps_state_and_updates_selection(desktop):
    from tkinter import ttk

    from freefall.windows_model_profiles import set_default, upsert

    profiles = upsert(desktop._model_profiles, "Cloud", "openai:old-model")
    desktop._store_profiles(set_default(profiles, "Cloud"))
    desktop.provider.set("openai:old-model")
    desktop.profile_tree.selection_set("Cloud")
    desktop._profile_selected()
    desktop._profile_dialog(desktop._selected_profile())

    dialog = next(widget for widget in desktop.root.winfo_children() if isinstance(widget, ui.tk.Toplevel))
    body = dialog.winfo_children()[0]
    fields = {
        int(widget.grid_info()["row"]): widget
        for widget in body.winfo_children()
        if widget.winfo_class() in {"TEntry", "TCombobox"}
    }
    fields[0].delete(0, "end")
    fields[0].insert(0, "Cloud renamed")
    fields[1].set("openrouter")
    fields[2].delete(0, "end")
    fields[2].insert(0, "google/gemini-example")
    button_frame = next(widget for widget in body.winfo_children() if isinstance(widget, ttk.Frame))
    next(widget for widget in button_frame.winfo_children() if widget.cget("text") == "Save profile").invoke()

    profile = desktop._model_profiles["profiles"][0]
    assert profile == {"name": "Cloud renamed", "spec": "openrouter:google/gemini-example", "enabled": True}
    assert desktop._model_profiles["default"] == "Cloud renamed"
    assert desktop.provider.get() == profile["spec"]
    assert json.loads((desktop._app.settings_path()).read_text(encoding="utf-8"))["provider"] == profile["spec"]
    assert not dialog.winfo_exists()


def test_saving_a_profile_clears_a_recovered_file_error(desktop, monkeypatch, tmp_path):
    from tkinter import ttk

    path = tmp_path / "desktop-models.json"
    path.write_text("{broken", encoding="utf-8")
    monkeypatch.setattr(desktop._app, "model_profiles_path", lambda: path)
    desktop._model_profiles = desktop._profile_data()
    assert desktop._model_profiles_error
    desktop._refresh_profile_views()
    assert "could not be loaded" in desktop.profile_status.get()

    desktop._profile_dialog()
    dialog = next(widget for widget in desktop.root.winfo_children() if isinstance(widget, ui.tk.Toplevel))
    body = dialog.winfo_children()[0]
    name_field = next(widget for widget in body.winfo_children() if widget.winfo_class() == "TEntry")
    name_field.insert(0, "Recovered")
    button_frame = next(widget for widget in body.winfo_children() if isinstance(widget, ttk.Frame))
    save_button = next(widget for widget in button_frame.winfo_children() if widget.cget("text") == "Save profile")
    save_button.invoke()

    assert desktop._model_profiles_error is None
    assert json.loads(path.read_text(encoding="utf-8"))["profiles"][0]["name"] == "Recovered"
    desktop._refresh_profile_views()
    assert "could not be loaded" not in desktop.profile_status.get()


def test_profile_editor_has_keyboard_close_and_focus_bindings(desktop):
    desktop._profile_dialog()
    dialog = next(widget for widget in desktop.root.winfo_children() if isinstance(widget, ui.tk.Toplevel))
    body = dialog.winfo_children()[0]
    fields = {
        int(widget.grid_info()["row"]): widget
        for widget in body.winfo_children()
        if widget.winfo_class() in {"TEntry", "TCombobox"}
    }

    assert dialog.bind("<Escape>")
    assert fields[0].bind("<Return>")
    assert fields[2].bind("<Return>")
    assert not fields[1].bind("<Return>")
    assert dialog.bind("<Alt-KeyPress-n>")
    assert dialog.bind("<Alt-KeyPress-v>")
    assert dialog.bind("<Alt-KeyPress-m>")
    assert dialog.resizable() == (1, 0)


def test_profile_actions_reflow_and_status_wrap_at_narrow_width(desktop):
    from types import SimpleNamespace

    positions = [button.grid_info() for button in desktop.profile_action_buttons.values()]
    assert [(position["row"], position["column"]) for position in positions] == [
        (0, 0), (0, 1), (0, 2), (1, 0), (1, 1), (1, 2)
    ]
    assert all(position["sticky"] == "ew" for position in positions)

    canvas_window = desktop.settings_canvas.find_all()[0]
    desktop._settings_canvas_resized(SimpleNamespace(width=420), canvas_window)
    assert int(desktop.profile_intro_label.cget("wraplength")) == 372
    assert int(desktop.profile_status_label.cget("wraplength")) == 372
    assert desktop.root.minsize() == (760, 640)
    assert desktop.profile_tree.bind("<Return>")
    assert desktop.profile_tree.bind("<F2>")


def test_tree_rows_scale_with_tk_display_density(tk_root):
    class MinimalLayout(ui.DesktopLayout):
        def _close(self):
            return None

        def _show_settings(self):
            return None

        def _quick_profile_selected(self, _event=None):
            return None

        def _build_workspace(self, _parent):
            return None

        def _build_settings_page(self, _page, _style):
            return None

        def _refresh_profile_views(self):
            return None

    root = app.tk.Toplevel(tk_root)
    root.withdraw()
    previous_scale = float(root.tk.call("tk", "scaling"))
    try:
        root.tk.call("tk", "scaling", 2.0)
        layout = MinimalLayout()
        layout.root = root
        layout.session_clock = app.tk.StringVar(root, "No session")
        layout.status = app.tk.StringVar(root, "Ready")
        layout._build_ui()
        style = ui.ttk.Style(root)
        assert int(style.lookup("Treeview", "rowheight")) == 48
    finally:
        root.destroy()
        tk_root.tk.call("tk", "scaling", previous_scale)


def test_profile_quick_switch_persists_selected_provider(desktop):
    from freefall.windows_model_profiles import upsert

    desktop._store_profiles(upsert(desktop._model_profiles, "Local", "ollama:llama3"))
    desktop.quick_profile.set("Local")
    desktop._quick_profile_selected()

    assert desktop.provider.get() == "ollama:llama3"
    saved = json.loads((desktop._app.settings_path()).read_text(encoding="utf-8"))
    assert saved["provider"] == "ollama:llama3"
    assert desktop.quick_profile.get() == "Local"


def test_profile_test_updates_button_and_status_without_blocking_ui(desktop, monkeypatch):
    from freefall.windows_model_profiles import upsert

    desktop._store_profiles(upsert(desktop._model_profiles, "Demo", "fake:demo"))
    desktop.profile_tree.selection_set("Demo")
    desktop._profile_selected()
    monkeypatch.setattr(desktop._app, "test_model_connection", lambda _spec: "Connection successful: fake:demo")

    class ImmediateThread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(ui.threading, "Thread", ImmediateThread)
    desktop._profile_test()
    assert str(desktop.profile_test_button["state"]) == "disabled"
    assert desktop.profile_test_button["text"] == "Testing…"

    desktop._drain_events()
    assert str(desktop.profile_test_button["state"]) == "normal"
    assert desktop.profile_test_button["text"] == "Test connection"
    assert desktop.profile_status.get() == "Demo: Connection successful: fake:demo"


def test_settings_mousewheel_scrolls_only_the_settings_page(desktop, monkeypatch):
    from types import SimpleNamespace

    desktop.main_notebook.select(desktop.settings_tab)
    desktop.root.update_idletasks()
    bounds = desktop.settings_canvas.bbox("all")
    assert bounds and bounds[3] > desktop.settings_canvas.winfo_height()

    calls = []
    monkeypatch.setattr(desktop.settings_canvas, "yview_scroll", lambda *args: calls.append(args))
    event = SimpleNamespace(widget=desktop.profile_tree, delta=-120)
    assert desktop._settings_mousewheel(event) == "break"
    assert calls == [(1, "units")]

    event = SimpleNamespace(widget=desktop.task, delta=120)
    assert desktop._settings_mousewheel(event) is None
    assert calls == [(1, "units")]


def test_talk_shortcut_releases_even_when_modifiers_are_released_first():
    assert app.hotkey_bindings("Ctrl+Shift+Space") == ("<Control-Shift-KeyPress-space>", "<KeyRelease-space>")
    assert app.hotkey_bindings("F8") == ("<KeyPress-F8>", "<KeyRelease-F8>")
    with pytest.raises(ValueError, match="Ctrl"):
        app.hotkey_bindings("Win+F8")


class FakeProcess:
    def __init__(self, output=""):
        self.stdin, self.stdout = io.StringIO(), io.StringIO(output)
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def wait(self):
        self.returncode = 0
        return 0

    def terminate(self):
        self.terminated = True
        self.returncode = -1

    def messages(self):
        return [json.loads(line) for line in self.stdin.getvalue().splitlines()]


class FakeShell:
    def __init__(self, callback, *, hotkey=None, talk_hotkey=None):
        from freefall.windows_shell import DEFAULT_HOTKEY, DEFAULT_TALK_HOTKEY, parse_hotkey

        self.callback = callback
        self.hotkey = parse_hotkey(hotkey or DEFAULT_HOTKEY)
        self.talk_hotkey = parse_hotkey(talk_hotkey or DEFAULT_TALK_HOTKEY)
        self.available = True
        self.status = "Running"
        self.stopped = False

    def start(self):
        self.stopped = False
        return self.available

    def stop(self):
        self.stopped = True


class RecordingOverlay:
    def __init__(self, _root):
        self.calls = []

    def __getattr__(self, method):
        return lambda *args, **kwargs: self.calls.append((method, args, kwargs))


@pytest.fixture(scope="module")
def tk_root():
    try:
        root = app.tk.Tk()
    except app.tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def desktop(monkeypatch, tmp_path, tk_root):
    from freefall import windows_overlay, windows_shell

    root = app.tk.Toplevel(tk_root)
    root.withdraw()
    monkeypatch.setattr(app, "_saved_preferences", lambda: {})
    monkeypatch.setattr(app, "initial_preferences", lambda: ("fake:demo", "local"))
    monkeypatch.setattr(app, "settings_path", lambda: tmp_path / "desktop.json")
    monkeypatch.setattr(windows_shell, "NativeShell", FakeShell)
    monkeypatch.setattr(windows_overlay, "CompanionOverlay", RecordingOverlay)
    monkeypatch.setattr(ui.DesktopController, "refresh_targets", lambda self: None)
    monkeypatch.setattr(ui.DesktopController, "refresh_displays", lambda self: None)
    monkeypatch.setattr(app, "credential_environment", lambda *args, **kwargs: {})
    real_threading = ui.threading
    monkeypatch.setattr(
        ui,
        "threading",
        SimpleNamespace(Thread=lambda *args, **kwargs: SimpleNamespace(start=lambda: None), Lock=real_threading.Lock),
    )
    monkeypatch.setattr(ui.messagebox, "showerror", lambda *args, **kwargs: pytest.fail(str(args)))
    value = app.FreefallDesktop(root)
    root.update_idletasks()
    yield value
    if not value._destroyed:
        if value.process:
            value.process.returncode = 0
            value._handle_exit(value.process, 0)
        value._destroy()


def test_desktop_hotkey_override_is_used_for_an_isolated_smoke(monkeypatch, tmp_path, tk_root):
    from freefall import windows_overlay, windows_shell

    root = app.tk.Toplevel(tk_root)
    root.withdraw()
    monkeypatch.setattr(app, "_saved_preferences", lambda: {"show_hotkey": "Ctrl+Alt+Space", "ptt_hotkey": "Ctrl+Alt+V"})
    monkeypatch.setattr(app, "initial_preferences", lambda: ("fake:demo", "local"))
    monkeypatch.setattr(app, "settings_path", lambda: tmp_path / "desktop.json")
    monkeypatch.setattr(windows_shell, "NativeShell", FakeShell)
    monkeypatch.setattr(windows_overlay, "CompanionOverlay", RecordingOverlay)
    monkeypatch.setattr(ui.DesktopController, "refresh_targets", lambda self: None)
    monkeypatch.setattr(ui.DesktopController, "refresh_displays", lambda self: None)
    monkeypatch.setattr(app, "credential_environment", lambda *args, **kwargs: {})
    monkeypatch.setattr(ui.threading, "Thread", lambda *args, **kwargs: SimpleNamespace(start=lambda: None))
    value = app.FreefallDesktop(root, hotkeys=("Ctrl+Alt+Shift+F24", "Ctrl+Alt+Shift+F23"))
    try:
        assert value.show_hotkey.get() == "Ctrl+Alt+Shift+F24"
        assert value.ptt_hotkey.get() == "Ctrl+Alt+Shift+F23"
        assert value.shell.hotkey.label == value.show_hotkey.get()
        assert value.shell.talk_hotkey.label == value.ptt_hotkey.get()
    finally:
        value._destroy()


def connect(desktop, monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr(ui.subprocess, "Popen", lambda *args, **kwargs: process)
    desktop.task.insert("1.0", "First task")
    desktop._start()
    desktop._handle_worker_event(dict(type="ready", session="test", control="fixture"))
    return process


def test_gui_reuses_worker_after_pause(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    assert process.messages()[0]["keep_alive"]
    desktop._stop()
    desktop._stop()
    assert process.messages()[-1] == {"type": "stop"}
    assert sum(m["type"] == "stop" for m in process.messages()) == 1
    assert not process.stdin.closed and desktop.process is process
    monkeypatch.setattr(ui.subprocess, "Popen", lambda *args, **kwargs: pytest.fail("must reuse worker"))
    desktop.task.insert("1.0", "Follow-up 你好")
    desktop._start()
    assert process.messages()[-1] == dict(type="text", text="Follow-up 你好")
    assert desktop.process is process


def test_gui_end_session_and_quit_send_shutdown(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop._close()
    assert process.messages()[-1] == {"type": "shutdown"}
    assert not desktop._destroyed and not process.terminated
    process.returncode = 0
    desktop._handle_exit(process, 0)
    assert desktop._destroyed and desktop.shell.stopped
    assert desktop.overlay.calls[-1][0] == "close"


def test_gui_disconnect_leaves_window_ready_for_new_session(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop._drive_consent = True
    desktop._disconnect()
    assert process.messages()[-1] == {"type": "shutdown"}
    assert not desktop._closing and not desktop._drive_consent
    process.returncode = 0
    desktop._handle_exit(process, 0)
    assert not desktop._destroyed and desktop.process is None
    assert str(desktop.start_button["state"]) == "normal"


def test_gui_tasks_steps_history_and_actions(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop._handle_protocol(dict(type="task.updated", data=dict(task_id=7, title="Read a page", state="active", notes=["Page opened"])))
    key = "7"
    assert desktop.active_tree.exists(key)
    assert "Page opened" in desktop.steps.get("1.0", "end")
    desktop._handle_protocol(dict(type="task.step", data=dict(task_id=7, text="Read the heading")))
    assert "Read the heading" in desktop.steps.get("1.0", "end")
    for action in ("activate", "finish", "dismiss"):
        desktop._task_action(action)
        assert process.messages()[-1] == dict(type=f"task.{action}", task_id=7)
    desktop._handle_protocol(dict(type="task.updated", data=dict(task_id=7, state="done")))
    assert desktop.history_tree.exists(key)
    assert not desktop.active_tree.exists(key)


def test_gui_overlay_maps_frame_coordinates(desktop):
    desktop._handle_worker_event(dict(type="frame", region=[-1920, -100, 1920, 1080], width=960, height=540))
    desktop._handle_protocol(dict(type="guide.point", data=dict(x=480, y=270, label="Here")))
    assert desktop.overlay.calls[-1] == ("point", (-960.0, 440.0, "Here"), {})
    desktop._handle_protocol(dict(type="ink.draw", data=dict(shape="rect", params=dict(x=1, y=2, w=3, h=4))))
    method, args, kwargs = desktop.overlay.calls[-1]
    assert method == "draw" and args[0] == "rect"
    assert kwargs["region"] == (-1920, -100, 1920, 1080)
    assert kwargs["frame_size"] == (960, 540)
    desktop._handle_protocol(dict(type="say", data=dict(text="Hello")))
    assert desktop.overlay.calls[-1] == ("say", ("Hello",), {})
    assert "Hello" in desktop.conversation.get("1.0", "end")
    desktop._handle_protocol(dict(type="ink.clear", data={}))
    assert desktop.overlay.calls[-1] == ("clear", (), {})


def test_gui_invalid_frames_do_not_replace_mapping(desktop):
    desktop._handle_worker_event(dict(type="frame", region=[0, 0, 100, 100], width=50, height=50))
    for event in (dict(region=[0, 0, 0, 100], width=50, height=50), dict(region=[0, 0, 100, 100], width=float("nan"), height=50), dict(region=None)):
        desktop._handle_worker_event(dict(type="frame", **event))
    assert desktop._frame_size == (50, 50)


def test_gui_confirmations_queue_and_pause_declines_pending(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    monkeypatch.setattr(desktop, "_show", lambda: None)
    desktop._answer_confirmation(dict(id="one", action="Publish", reason="Public change"))
    first = desktop._confirmation_dialog
    desktop._answer_confirmation(dict(id="two", action="Send", reason="External message"))
    assert desktop._confirmation_dialog is first
    desktop._confirm_answer(False)
    assert process.messages()[-1] == dict(type="confirm", id="one", approved=False)
    assert desktop._confirmation["id"] == "two"
    desktop._stop()
    assert dict(type="confirm", id="two", approved=False) in process.messages()
    assert desktop._confirmation_dialog is None
    assert process.messages()[-1] == dict(type="stop")


def test_gui_ptt_repeats_and_release_are_balanced(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop._ptt_press()
    desktop._ptt_press()
    desktop._ptt_release()
    desktop._ptt_release()
    assert process.messages()[-2:] == [dict(type="audio.start"), dict(type="audio.end")]
    assert not desktop._audio_started


def test_gui_does_not_drop_ptt_or_text_while_a_task_is_active(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop._update_task(dict(task_id="active", title="Working", state="active"))
    assert str(desktop.talk_button["state"]) == "disabled"
    assert str(desktop.start_button["state"]) == "disabled"
    desktop._ptt_press()
    desktop.task.insert("1.0", "Keep this for later")
    desktop._start()
    assert desktop.task.get("1.0", "end").strip() == "Keep this for later"
    assert not any(message.get("type") in {"audio.start", "text"} for message in process.messages())
    desktop._update_task(dict(task_id="active", title="Working", state="done"))
    assert str(desktop.talk_button["state"]) == "normal"


def test_gui_release_before_ready_does_not_start_audio(desktop, monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr(ui.subprocess, "Popen", lambda *args, **kwargs: process)
    desktop._ptt_press()
    assert process.messages()[0]["voice"]
    desktop._ptt_release()
    desktop._handle_worker_event(dict(type="ready"))
    assert [m["type"] for m in process.messages()] == ["start"]


def test_gui_hold_through_ready_starts_audio_once(desktop, monkeypatch):
    process = FakeProcess()
    monkeypatch.setattr(ui.subprocess, "Popen", lambda *args, **kwargs: process)
    desktop._ptt_press()
    desktop._handle_worker_event(dict(type="ready"))
    desktop._handle_worker_event(dict(type="ready"))
    desktop._ptt_release()
    assert [m["type"] for m in process.messages()] == ["start", "audio.start", "audio.end"]


def test_gui_realtime_toggle_uses_existing_session(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop.realtime.set(True)
    desktop._toggle_realtime()
    desktop.realtime.set(False)
    desktop._toggle_realtime()
    assert process.messages()[-2:] == [dict(type="live.start"), dict(type="live.stop")]
    desktop._handle_protocol(dict(type="live.state", data=dict(on=False, error="Microphone unavailable")))
    assert not desktop.realtime.get() and desktop.status.get() == "Microphone unavailable"


def test_gui_drive_confirmation_and_revocation(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop.provider.set("openai:test")
    monkeypatch.setattr(ui.messagebox, "askokcancel", lambda *args, **kwargs: False)
    desktop.mode_label.set("Control computer")
    desktop._mode_selected()
    assert desktop.mode.get() == "dry-run" and not desktop._drive_consent
    monkeypatch.setattr(ui.messagebox, "askokcancel", lambda *args, **kwargs: True)
    desktop.mode_label.set("Control computer")
    desktop._mode_selected()
    assert process.messages()[-1] == dict(type="set_mode", mode="drive", drive_consent=True)
    desktop._handle_worker_event(dict(type="mode", mode="drive"))
    desktop.mode_label.set("Guide me")
    desktop._mode_selected()
    assert process.messages()[-1] == dict(type="set_mode", mode="guide", drive_consent=False)


def test_gui_target_refresh_keeps_process_identity_and_saves_name(desktop):
    target = SimpleNamespace(name="notepad.exe", pid=42, start_time=100)
    desktop.target.set("notepad.exe")
    desktop._apply_targets([target])
    assert desktop._target_value() == 42
    assert desktop._target_value(for_preferences=True) == "notepad.exe"
    desktop._apply_targets([])
    assert desktop.target.get() == "notepad.exe"


def test_gui_tray_failure_keeps_an_exit_route(desktop, monkeypatch):
    hidden, closed = [], []
    monkeypatch.setattr(desktop.root, "withdraw", lambda: hidden.append(True))
    monkeypatch.setattr(desktop, "_close", lambda: closed.append(True))
    desktop.shell.available = False
    desktop._hide()
    assert closed and not hidden
    desktop.shell.available = True
    desktop._hide()
    assert hidden


def test_gui_worker_reader_queues_all_json_and_literal_logs(desktop):
    output = 'plain log\n[]\n{"type":"ready","session":"test"}\n{"type":"protocol","event":{"type":"say","data":{"text":"hi"}}}\n'
    process = FakeProcess(output)
    desktop._read_child(process)
    queued = [desktop.events.get_nowait() for _ in range(5)]
    assert [kind for kind, value in queued] == ["line", "line", "worker", "worker", "exit"]
    assert all(value[0] is process for kind, value in queued)
    assert "hi" not in desktop.conversation.get("1.0", "end")


def test_gui_stale_worker_cannot_close_current_session(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    old = FakeProcess()
    desktop.events.put(("exit", (old, 0)))
    desktop.events.put(("worker", (old, dict(type="protocol", event=dict(type="say", data=dict(text="stale"))))))
    desktop._drain_events()
    assert desktop.process is process
    assert "stale" not in desktop.conversation.get("1.0", "end")


def test_gui_failed_start_preserves_task_and_reports_error(desktop, monkeypatch):
    errors = []
    monkeypatch.setattr(ui.messagebox, "showerror", lambda *args, **kwargs: errors.append(args))
    def fail(*args, **kwargs):
        raise OSError("Worker missing")
    monkeypatch.setattr(ui.subprocess, "Popen", fail)
    desktop.task.insert("1.0", "Keep this task")
    desktop._start()
    assert desktop.process is None and errors[0][1] == "Worker missing"
    assert desktop.task.get("1.0", "end").strip() == "Keep this task"


def test_gui_native_worker_events_and_speech_switch(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop._handle_protocol(dict(type="task.updated", data=dict(task_id=9, title="Native task", state="active")))
    desktop._handle_worker_event(dict(type="step", line="Inspect the page", ok=True))
    assert "Inspect the page" in desktop.steps.get("1.0", "end")
    desktop._handle_worker_event(dict(type="guide", x=-100, y=250, label="Button"))
    assert desktop.overlay.calls[-1] == ("point", (-100, 250, "Button"), {})
    desktop._handle_worker_event(dict(type="mode", mode="guide"))
    assert desktop.mode.get() == "guide"
    desktop._handle_worker_event(dict(type="error", message="App is minimized"))
    assert desktop.status.get() == "App is minimized"
    assert "Error\nApp is minimized" in desktop.conversation.get("1.0", "end")
    assert desktop.overlay.calls[-1] == ("status", ("Error", "App is minimized"), {})
    desktop.speech.set(True)
    desktop._toggle_speech()
    desktop.speech.set(False)
    desktop._toggle_speech()
    assert process.messages()[-2:] == [dict(type="speech", enabled=True), dict(type="speech", enabled=False)]


def test_new_task_keeps_draft_and_active_task(desktop):
    desktop.task.insert("1.0", "Keep this draft")
    desktop._update_task(dict(task_id=5, title="Still running", state="active"))
    desktop._new_task()
    assert desktop.task.get("1.0", "end").strip() == "Keep this draft"
    assert desktop._selected_task == "5"
    assert "Pause the current task" in desktop.status.get()


def test_failed_worker_start_keeps_the_original_task_after_exit(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    sent = process.messages()[0]["text"]
    desktop._handle_worker_event(dict(type="error", message="could not initialize capture"))
    process.returncode = 2
    desktop._handle_exit(process, 2)
    assert desktop.task.get("1.0", "end").strip() == sent
    assert desktop.status.get() == "could not initialize capture"
    assert desktop.overlay.calls[-1] == ("status", ("Error", "could not initialize capture"), {})


def test_error_reason_survives_a_generic_error_label_and_is_not_duplicated(desktop):
    desktop._handle_worker_event(dict(type="error", message="Model connection refused"))
    desktop._handle_protocol(dict(type="computer.label.updated", data=dict(label="Error")))
    desktop._handle_worker_event(dict(type="error", message="Model connection refused"))
    assert desktop.status.get() == "Model connection refused"
    assert desktop.conversation.get("1.0", "end").count("Model connection refused") == 1
    assert desktop.overlay.calls[-1] == ("status", ("Error", "Model connection refused"), {})


def test_terminal_listening_label_does_not_hide_task_error(desktop):
    desktop._handle_worker_event(dict(type="error", message="Browser could not be opened"))
    desktop._handle_protocol(dict(type="computer.label.updated", data=dict(label="Listening")))
    assert desktop.status.get() == "Browser could not be opened"
    assert desktop.overlay.calls[-1] == ("status", ("Error", "Browser could not be opened"), {})


def test_graceful_worker_exit_keeps_a_reported_error_visible(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop._handle_worker_event(dict(type="error", message="The browser could not be opened"))
    process.returncode = 0

    desktop._handle_exit(process, 0)

    assert desktop.status.get() == "The browser could not be opened"
    assert desktop.conversation.get("1.0", "end").count("The browser could not be opened") == 1
    assert desktop.overlay.calls[-1] == ("status", ("Error", "The browser could not be opened"), {})


@pytest.mark.parametrize("operation", ["task", "audio.end", "pause", "live.start", "speech", "mode"])
def test_local_worker_command_failures_use_the_shared_error_surface(desktop, monkeypatch, operation):
    process = connect(desktop, monkeypatch)

    def fail(_message):
        raise OSError("Worker pipe closed")

    monkeypatch.setattr(desktop, "_send", fail)
    if operation == "task":
        desktop._update_task(dict(task_id=23, title="Open a page", state="active"))
        desktop._task_action("finish")
    elif operation == "audio.end":
        desktop._audio_started = True
        desktop._ptt_release()
    elif operation == "pause":
        desktop._stop()
    elif operation == "live.start":
        desktop.realtime.set(True)
        desktop._toggle_realtime()
        assert desktop.realtime.get() is False
    elif operation == "speech":
        desktop.speech.set(True)
        desktop._toggle_speech()
        assert desktop.speech.get() is False
    elif operation == "mode":
        desktop.mode_label.set("Guide me")
        desktop._mode_selected()
        assert desktop.mode.get() == desktop._accepted_mode

    assert desktop.status.get() == "Worker pipe closed"
    assert "Worker pipe closed" in desktop.conversation.get("1.0", "end")
    assert desktop.overlay.calls[-1] == ("status", ("Error", "Worker pipe closed"), {})
    assert desktop.process is process


def test_live_failure_is_visible_in_conversation(desktop):
    desktop._handle_protocol(dict(type="live.state", data=dict(on=False, error="Microphone unavailable")))
    assert "Microphone unavailable" in desktop.conversation.get("1.0", "end")
    assert desktop._worker_error == "Microphone unavailable"


def test_new_task_keeps_unsent_draft_without_an_active_task(desktop):
    desktop.task.insert("1.0", "Unsent draft")
    desktop._show_settings()
    desktop.new_task_button.invoke()
    assert desktop.main_notebook.select() == str(desktop.workspace_tab)
    assert desktop.task.get("1.0", "end").strip() == "Unsent draft"


def test_failed_start_never_overwrites_a_newer_draft(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop.task.insert("1.0", "Newer draft")
    process.returncode = 2
    desktop._handle_exit(process, 2)
    assert desktop.task.get("1.0", "end").strip() == "Newer draft"


def test_profile_editor_accepts_tk_event_argument(desktop, monkeypatch):
    from freefall.windows_model_profiles import upsert

    desktop._store_profiles(upsert(desktop._model_profiles, "Demo", "fake:demo"))
    desktop.profile_tree.selection_set("Demo")
    opened = []
    monkeypatch.setattr(desktop, "_profile_dialog", lambda profile: opened.append(profile))
    desktop._profile_edit(SimpleNamespace(widget=desktop.profile_tree))
    assert opened == [desktop._model_profiles["profiles"][0]]


@pytest.mark.parametrize("width,height", [(760, 640), (1080, 850), (1280, 900)])
def test_workspace_keeps_composer_and_controls_inside_window(desktop, tk_root, width, height):
    tk_root.deiconify()
    desktop.root.geometry(f"{width}x{height}+0+0")
    desktop.root.deiconify()
    desktop.root.update()
    try:
        left, top = desktop.root.winfo_rootx(), desktop.root.winfo_rooty()
        right, bottom = left + desktop.root.winfo_width(), top + desktop.root.winfo_height()
        for widget in (desktop.task, desktop.start_button, desktop.stop_button, desktop.talk_button,
                       desktop.end_button, desktop.mode_choice, desktop.capture_choice,
                       desktop.activate_button, desktop.finish_button, desktop.dismiss_button):
            assert widget.winfo_ismapped(), f"{widget} {widget.cget('text') if 'text' in widget.keys() else ''}"
            assert widget.winfo_width() > 10 and widget.winfo_height() > 10, str(widget)
            assert left <= widget.winfo_rootx() and widget.winfo_rootx() + widget.winfo_width() <= right, str(widget)
            assert top <= widget.winfo_rooty() and widget.winfo_rooty() + widget.winfo_height() <= bottom, str(widget)
        assert desktop.conversation.winfo_ismapped() and desktop.conversation.winfo_height() >= 50, (
            f"conversation={desktop.conversation.winfo_width()}x{desktop.conversation.winfo_height()}"
            f" mapped={desktop.conversation.winfo_ismapped()}"
            f" workspace={desktop.workspace_tab.winfo_width()}x{desktop.workspace_tab.winfo_height()}"
            f" grid={tuple(desktop.workspace_tab.grid_bbox(0, row) for row in range(5))}"
            f" choices={desktop.mode_choice.master.winfo_width()}x{desktop.mode_choice.master.winfo_height()}"
            f" target={desktop.target_choice.master.winfo_width()}x{desktop.target_choice.master.winfo_height()}"
            f" panel={desktop.conversation.master.winfo_width()}x{desktop.conversation.master.winfo_height()}"
            f" details={desktop.detail.winfo_width()}x{desktop.detail.winfo_height()}"
            f" composer={desktop.composer.winfo_width()}x{desktop.composer.winfo_height()}"
        )
    finally:
        desktop.root.withdraw()
        tk_root.withdraw()


def test_gui_global_talk_shortcut_works_in_a_text_session(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    assert process.messages()[0]["voice"] is False
    desktop.events.put(("shell", "talk.start"))
    desktop._drain_events()
    desktop.events.put(("shell", "talk.end"))
    desktop._drain_events()
    assert process.messages()[-2:] == [dict(type="audio.start"), dict(type="audio.end")]


def test_gui_hotkey_settings_update_native_shell_and_local_binding(desktop):
    old = desktop.shell
    desktop.show_hotkey.set("Ctrl+Alt+F10")
    desktop.ptt_hotkey.set("Ctrl+Shift+F9")
    desktop._save_preferences()
    assert old.stopped and desktop.shell is not old
    assert desktop.shell.hotkey.label == "Ctrl+Alt+F10"
    assert desktop.shell.talk_hotkey.label == "Ctrl+Shift+F9"
    assert desktop.root.bind("<Control-Shift-KeyPress-F9>")
    assert desktop.root.bind("<KeyRelease-Control_L>")
    assert desktop.root.bind("<KeyRelease-Shift_L>")
    assert json.loads(app.settings_path().read_text())["ptt_hotkey"] == "Ctrl+Shift+F9"


def test_gui_republished_history_does_not_duplicate_tasks(desktop, monkeypatch):
    connect(desktop, monkeypatch)
    event = dict(task_id=12, title="Remember me", state="done")
    desktop._update_task(event)
    desktop._session_number += 1
    desktop._update_task(event)
    assert len(desktop._tasks) == 1
    desktop._selected_task = "12"
    desktop._task_action("activate")
    assert desktop.process.messages()[-1] == dict(type="task.activate", task_id=12)


def test_gui_mode_change_waits_for_worker_and_reverts_on_failure(desktop, monkeypatch):
    process = connect(desktop, monkeypatch)
    desktop.mode_label.set("Guide me")
    desktop._mode_selected()
    assert str(desktop.start_button["state"]) == "disabled"
    desktop.task.insert("1.0", "Wait for the mode")
    desktop._start()
    assert process.messages()[-1]["type"] == "set_mode"
    desktop._handle_worker_event(dict(type="error", message="Mode unavailable"))
    assert desktop.mode.get() == "dry-run"
    assert desktop._pending_mode is None
    assert str(desktop.start_button["state"]) == "normal"
