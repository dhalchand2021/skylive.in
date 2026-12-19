"""The Linux desktop app's rules, without GTK, a display, a brain or a client.

The windows themselves run in clients/linux/scripts/e2e.sh (app_e2e.py)."""

import json
import re
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "clients/linux/app"
sys.path.insert(0, str(APP))

from freefall_app import flight, launch, model, settings  # noqa: E402

NOW = 1000.0


def feed(m, *events, now=NOW):
    for event in events:
        m.apply(event, now)


@pytest.fixture
def running():
    """A model with one task running in a dry-run session."""
    m = model.Model()
    feed(
        m,
        {"event": "ready", "recipients": ["OpenAI"], "consent_needed": False},
        {"event": "session", "session": "s_1", "mode": "dry-run"},
        {"event": "task", "id": "1", "state": "active", "title": "open the report"},
    )
    return m


# ---- what is sent, and to whom


def test_the_model_names_who_receives_the_screen_and_asks_first():
    m = model.Model()
    feed(m, {"event": "ready", "recipients": ["OpenAI", "Google"], "consent_needed": True})
    assert m.consent_needed
    assert m.sending() == "Shares your screen while it works, with OpenAI, Google"
    assert m.sending("Firefox") == "Shares only Firefox while it works, with OpenAI, Google"
    feed(m, {"event": "consent", "accepted": False})
    assert m.consent_needed
    feed(m, {"event": "consent", "accepted": True})
    assert not m.consent_needed


def test_a_local_setup_says_that_nothing_leaves():
    m = model.Model()
    feed(m, {"event": "ready", "recipients": [], "consent_needed": True})
    assert "stays on this computer" in m.sending()


# ---- confirmations


def test_an_approval_counts_only_for_the_open_question_after_it_settled(running):
    feed(running, {"event": "confirm", "id": "k1", "summary": "Send", "seconds": 60})
    assert running.state == "waiting"
    assert not running.may_approve("k1", NOW + 0.2), "a click already on its way approves nothing"
    assert running.may_approve("k1", NOW + model.APPROVE_SETTLE)
    assert not running.may_approve("k0", NOW + 5)
    assert not running.may_approve("k1", NOW + 60), "no answer in time is a no"


def test_a_question_without_an_answer_closes(running):
    feed(running, {"event": "confirm", "id": "k1", "summary": "Send", "seconds": 60})
    assert not running.tick(NOW + 59)
    assert running.tick(NOW + 60) and running.confirm is None


@pytest.mark.parametrize("end", [{"event": "stopped", "by": "escape"}, {"event": "closed", "message": "gone"}])
def test_the_end_of_the_work_closes_the_question_and_the_task(running, end):
    feed(running, {"event": "command", "id": "c1", "line": "click 1 2", "point": [1, 2]})
    feed(running, {"event": "confirm", "id": "k1", "summary": "Send", "seconds": 60}, end)
    assert running.confirm is None and running.current is None
    assert running.tasks[0].state == "stopped" and running.tasks[0].steps[0].status == "failed"


# ---- tasks and steps


def test_a_dry_run_never_says_that_it_did_something(running):
    feed(
        running,
        {"event": "command", "id": "c1", "line": 'type "hello"', "point": None},
        {"event": "result", "id": "c1", "ok": True},
    )
    assert running.tasks[0].steps[0].text == "Type \u201chello\u201d"
    running.mode = "background"
    feed(
        running,
        {"event": "command", "id": "c2", "line": "click 10 20", "point": [10, 20]},
        {"event": "result", "id": "c2", "ok": True},
    )
    assert running.tasks[0].steps[1].text == "Clicked"
    assert running.point == (10.0, 20.0)


def test_talking_is_not_a_step(running):
    feed(
        running, {"event": "command", "id": "c1", "line": 'say "hi"'}, {"event": "command", "id": "c2", "line": "wait"}
    )
    assert [s.line for s in running.tasks[0].steps] == ["wait"]


def test_ids_that_restart_in_a_new_session_do_not_touch_the_old_task(running):
    feed(running, {"event": "command", "id": "c1", "line": "wait"}, {"event": "task", "id": "1", "state": "done"})
    feed(
        running,
        {"event": "session", "session": "s_2", "mode": "dry-run"},
        {"event": "task", "id": "1", "state": "active", "title": "second"},
        {"event": "command", "id": "c1", "line": "wait"},
        {"event": "result", "id": "c1", "ok": False},
    )
    second, first = running.tasks
    assert (first.state, second.state) == ("done", "active")
    assert (first.steps[0].status, second.steps[0].status) == ("active", "failed")


def test_listening_shows_only_while_the_microphone_is_open():
    m = model.Model()
    feed(m, {"event": "ready"}, {"event": "label", "label": "Listening"})
    assert (m.shown, m.headline()) == ("idle", "Ready")
    m.listening = True
    assert (m.shown, m.headline()) == ("listening", "Listening")


def test_after_a_stop_it_is_ready_not_paused(running):
    feed(running, {"event": "label", "label": "Paused"})
    assert running.shown == "paused", "the user took over while a task runs"
    feed(running, {"event": "stopped", "by": "app"}, {"event": "label", "label": "Paused"})
    assert running.shown == "idle"


def test_done_goes_back_to_ready(running):
    feed(running, {"event": "task", "id": "1", "state": "done", "title": "t"}, {"event": "label", "label": "Listening"})
    assert running.shown == "done"
    assert running.tick(NOW + model.DONE_SHOWN) and running.shown == "idle"


def test_an_error_is_told_in_full_and_short():
    m = model.Model()
    why = "No key for OpenAI. Paste it in Settings > Models."
    feed(m, {"event": "error", "code": "missing_key", "message": why})
    assert (m.answer, m.answer_is_problem) == (why, True)
    assert len(m.word()) <= 40 and m.word().startswith("No key for OpenAI")


def test_history_survives_a_restart_and_a_bad_row(running):
    feed(running, {"event": "command", "id": "c1", "line": "wait"}, {"event": "result", "id": "c1", "ok": True})
    assert model.dump(running.tasks) == [], "a running task is not history"
    feed(running, {"event": "task", "id": "1", "state": "done", "title": "open the report"})
    rows = json.loads(json.dumps(model.dump(running.tasks)))
    assert model.load([{"nonsense": 1}, "x", *rows]) == running.tasks
    assert model.load(None) == []


# ---- settings


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return tmp_path


def test_settings_start_in_dry_run_with_no_key_and_no_voice(home):
    s = settings.load()
    assert (s.effective_mode, s.spec, s.speech, s.onboarded) == ("dry-run", "fake:demo", "off", False)
    assert s.key_names() == []


def test_settings_round_trip_and_a_wrong_value_falls_back(home):
    settings.save(settings.Settings(provider="OpenAI", mode="guide"))
    path = home / "config/freefall/app.json"
    if sys.platform != "win32":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert (settings.load().provider, settings.load().mode) == ("OpenAI", "guide")
    path.write_text('{"provider": 7, "mode": "guide", "later": true}')
    assert (settings.load().provider, settings.load().mode) == ("Demo", "guide")
    path.write_text("not json")
    assert settings.load() == settings.Settings()


def test_the_demo_model_and_drive_never_act():
    assert settings.Settings(provider="Demo", mode="background").effective_mode == "dry-run"
    assert settings.Settings(provider="OpenAI", mode="drive").effective_mode == "dry-run"
    assert settings.Settings(provider="OpenAI", mode="background").needs_app


def test_the_appimage_offers_no_speech_model_it_cannot_run():
    assert [s[0] for s in settings.speech_choices({})][1] == "parakeet:v3"
    assert [s[0] for s in settings.speech_choices({"FREEFALL_APPRUN": "/x"})] == [
        "off",
        "openai:gpt-4o-mini-transcribe",
    ]


def test_the_providers_are_the_mac_apps():
    swift = (ROOT / "app/Sources/FreefallCore/BrainLaunch.swift").read_text(encoding="utf-8")
    rows = [row.partition("\n\n")[0] for row in swift.split("Provider(name: ")[1:]]
    for p in settings.PROVIDERS:
        row = next(r for r in rows if r.startswith(f'"{p.name}", vendor: "{p.vendor}"'))
        assert f'"{p.model}"' in row and (p.key is None or f'"{p.key}"' in row), row


# ---- starting the brain and the client


def test_shortcut_portal_id_matches_the_stop_shortcut():
    monitor = (ROOT / "clients/linux/src/monitor.rs").read_text(encoding="utf-8")
    default = re.search(r'^pub const DEFAULT_APP_ID:\s*&str\s*=\s*"([^"]+)";', monitor, re.M)
    assert default, "could not find the client's DEFAULT_APP_ID"
    assert launch.portal_app_id({}) == default[1]
    assert launch.portal_app_id({"FREEFALL_APP_ID": ""}) == default[1]
    assert launch.portal_app_id({"FREEFALL_APP_ID": " \t "}) == default[1]
    assert launch.portal_app_id({"FREEFALL_APP_ID": "  io.example.Freefall\t"}) == "io.example.Freefall"


def test_keys_reach_only_the_brain_and_never_its_arguments():
    s = settings.Settings(provider="OpenAI", speech="openai:gpt-4o-mini-transcribe")
    assert s.key_names() == ["OPENAI_API_KEY"]
    assert settings.Settings(provider="Demo", speech=s.speech).key_names() == ["OPENAI_API_KEY"]
    shell = {"PATH": "/bin", "FREEFALL_OWNER_TOKEN": "stale", "FREEFALL_OWNER_BRAIN": "stale"}
    env = launch.brain_env(shell, {"OPENAI_API_KEY": "synthetic", "GEMINI_API_KEY": ""}, "t" * 64)
    assert (env["OPENAI_API_KEY"], env["FREEFALL_APP_KEYS"]) == ("synthetic", "OPENAI_API_KEY")
    assert (env["FREEFALL_OWNER_TOKEN"], env["FREEFALL_EXIT_WITH_APP"]) == ("t" * 64, "1")
    assert "GEMINI_API_KEY" not in env and "FREEFALL_OWNER_BRAIN" not in env
    args = launch.brain_args(s, 4321)
    assert "synthetic" not in " ".join(args) and "--only-named-hosted" in args
    client = launch.client_env(env, launch.brain_url(4321), "t" * 64)
    assert "OPENAI_API_KEY" not in client
    assert client["FREEFALL_OWNER_BRAIN"] == "ws://127.0.0.1:4321/v1/session"


def test_the_client_gets_the_bound_app_by_pid():
    s = settings.Settings(provider="OpenAI", mode="background")
    with pytest.raises(ValueError):
        launch.client_args(s, "ws://x", None)
    args = launch.client_args(s, "ws://x", ("Text Editor", 42))
    assert args[-4:] == ["--private", "pid:42", "--app-name", "Text Editor"]
    assert "--private" not in launch.client_args(settings.Settings(), "ws://x", ("Text Editor", 42))


def test_the_appimage_and_a_checkout_name_their_programs(tmp_path):
    assert launch.brain_command({"FREEFALL_APPRUN": "/a b/AppRun"}) == ["/a b/AppRun", "brain"]
    assert launch.client_command({"FREEFALL_APPRUN": "/a b/AppRun"}) == ["/a b/AppRun", "client"]
    built = tmp_path / "clients/target/debug/freefall-linux"
    assert "cargo build" in launch.missing(launch.client_command({}, tmp_path))
    built.parent.mkdir(parents=True)
    built.touch()
    assert launch.client_command({}, tmp_path) == [str(built)]
    assert launch.missing([str(built)]) == ""


# ---- the Drop


def test_a_flight_arcs_up_from_start_to_target():
    f = flight.Flight.plan((0, 600), (900, 600), now=10.0)
    assert f.duration == 1.0
    assert f.pose(10.0)[0] == (0, 600) and f.pose(11.0)[0] == (900, 600)
    middle = f.pose(10.5)
    assert middle[0][1] < 600 and middle[2] == pytest.approx(1.12)
    assert abs(middle[1]) <= flight.MAX_TILT
    assert f.finished(11.0) and not f.trail(11.0)
    assert 0 < len(f.trail(10.2)) <= flight.TRAIL
    assert flight.Flight.plan((5, 5), (5, 5), now=0.0).pose(1.0)[0] == (5, 5)


# ---- the windows' source, read without GTK


def theme_palette():
    source = (APP / "freefall_app/ui/theme.py").read_text(encoding="utf-8")
    pairs = re.findall(r'^    "(\w+)": \("(#\w{6})", "(#\w{6})"\)', source, re.M)
    return {name: (light, dark) for name, light, dark in pairs}


def contrast(a, b):
    def luminance(colour):
        parts = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("dark", [0, 1])
@pytest.mark.parametrize("ink", ["ink", "ink2", "ink3"])
@pytest.mark.parametrize("ground", ["surface", "sunken"])
def test_text_is_readable_in_both_themes(ink, ground, dark):
    colours = theme_palette()
    assert contrast(colours[ink][dark], colours[ground][dark]) >= 4.5


def test_only_the_ui_package_loads_the_toolkit():
    """The rules above stay testable anywhere: no GTK in the pure modules."""
    for name in ("model", "settings", "flight", "launch"):
        assert "gi" not in re.findall(r"^\s*(?:from|import) (\w+)", (APP / f"freefall_app/{name}.py").read_text(), re.M)


@pytest.mark.skipif(sys.platform == "win32", reason="a shell script stands in for the dialog")
def test_without_gtk_a_dialog_says_what_to_install(tmp_path, monkeypatch, capsys):
    from freefall_app import __main__ as start

    shown = tmp_path / "shown"
    dialog = tmp_path / "kdialog"
    dialog.write_text(f'#!/bin/sh\nprintf "%s" "$2" > "{shown}"\n')
    dialog.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    start.tell(start.MISSING)
    assert shown.read_text() == start.MISSING
    assert "libadwaita" in capsys.readouterr().err
