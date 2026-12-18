"""The Nexus key comes from `nexus login`, not from Freefall.app's Keychain items."""

import asyncio
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from test_firstrun import ALL_OK, _clear_keys, _Run, _session

from freefall import config
from freefall.cli import app_selection, doctor_fixes, selected_key_report, serve_notes
from freefall.config import Config, nexus_keychain_key, refresh_nexus_keychain_key
from freefall.server import session
from freefall.server.dispatch import MissingKey

KEY = "fw_" + "a" * 44
NEW_KEY = "fw_" + "b" * 44


@pytest.fixture
def no_env_keys(monkeypatch):
    _clear_keys(monkeypatch)
    for name in ("NEXUS_API_KEY", "FIREWORKS_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def security(monkeypatch):
    """Stands in for /usr/bin/security: set `.result` to a result or an exception."""
    stub = SimpleNamespace(result=None, calls=0)

    def run(argv, **kwargs):
        stub.calls += 1
        if isinstance(stub.result, Exception):
            raise stub.result
        return stub.result

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(config, "_nexus_key", None)
    monkeypatch.setattr(config.subprocess, "run", run)
    return stub


def found(key):
    return SimpleNamespace(returncode=0, stdout=key + "\n")


NOT_FOUND = SimpleNamespace(returncode=44, stdout="")
LOCKED = SimpleNamespace(returncode=36, stdout="")


def test_a_found_key_is_read_once(security):
    security.result = found(KEY)
    assert nexus_keychain_key() == KEY
    assert nexus_keychain_key() == KEY
    assert security.calls == 1


def test_a_missing_key_is_looked_up_again(security):
    security.result = NOT_FOUND
    assert nexus_keychain_key() is None
    security.result = found(KEY)
    assert nexus_keychain_key() == KEY


def test_a_refresh_follows_login_and_logout(security):
    security.result = found(KEY)
    nexus_keychain_key()
    security.result = found(NEW_KEY)
    refresh_nexus_keychain_key()
    assert nexus_keychain_key() == NEW_KEY
    security.result = NOT_FOUND
    assert refresh_nexus_keychain_key() is None


@pytest.mark.parametrize("failure", [LOCKED, subprocess.TimeoutExpired("security", 2), OSError()])
def test_a_refresh_without_an_answer_keeps_the_key(security, failure):
    security.result = found(KEY)
    nexus_keychain_key()
    security.result = failure
    assert refresh_nexus_keychain_key() == KEY


def test_no_keychain_outside_macos(security, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert nexus_keychain_key() is None
    assert security.calls == 0


def test_doctor_accepts_the_nexus_login_key_for_the_app(no_env_keys, monkeypatch):
    monkeypatch.setattr(config, "nexus_keychain_key", lambda: KEY)
    cfg = Config(provider="nexus:auto", decider="local")
    app = app_selection(_Run("Nexus", False))
    assert app == ("Nexus", True)
    report = selected_key_report(cfg, *app)
    assert report[1] == "Freefall.app uses Nexus, with the key from nexus login."
    assert not any("FAIL" in line for line in report)
    assert doctor_fixes(ALL_OK, {"nexus"}, set(), cfg, app=app) == []


def test_doctor_says_to_log_in_when_the_app_has_no_nexus_key(no_env_keys):
    app = app_selection(_Run("Nexus", True))
    assert app == ("Nexus", False)
    cfg = Config(provider="openrouter:x/y", decider="local")
    line = selected_key_report(cfg, *app)[1]
    assert line.startswith("FAIL") and "nexus login" in line
    fix = doctor_fixes(ALL_OK, {"openrouter"}, set(), cfg, app=app)[-1]
    assert "nexus login" in fix and "Settings" not in fix


@pytest.mark.parametrize("started_by_app", [True, False])
def test_serve_says_to_log_in_without_a_nexus_key(no_env_keys, monkeypatch, started_by_app):
    if started_by_app:
        monkeypatch.setenv("FREEFALL_APP_KEYS", "")
    else:
        monkeypatch.delenv("FREEFALL_APP_KEYS", raising=False)
    notes = serve_notes(Config(provider="nexus:auto", decider="local"))
    note = next(n for n in notes if n.startswith("model nexus:auto"))
    assert "nexus login" in note and "Settings" not in note
    assert ("NEXUS_API_KEY" in note) is not started_by_app  # the app strips inherited keys


def test_missing_key_message_says_to_log_in(monkeypatch):
    monkeypatch.delenv("FREEFALL_APP_KEYS", raising=False)
    assert str(MissingKey("nexus", "NEXUS_API_KEY")) == (
        "No key for Fireworks Nexus. Run nexus login, or set NEXUS_API_KEY."
    )
    monkeypatch.setenv("FREEFALL_APP_KEYS", "")
    assert str(MissingKey("nexus", "NEXUS_API_KEY")) == "No key for Fireworks Nexus. Run nexus login."


def test_a_task_refreshes_the_stored_key_off_the_event_loop(no_env_keys, monkeypatch):
    monkeypatch.setattr(config, "nexus_keychain_key", lambda: KEY)
    refreshed = threading.Event()
    threads = []

    def refresh():
        threads.append(threading.current_thread())
        refreshed.set()

    monkeypatch.setattr(session, "refresh_nexus_keychain_key", refresh)

    async def run():
        async with _session(Config(provider="fake:demo", decider="local"), "dry-run") as (_, s):
            s.require_key("nexus:auto")
            assert await asyncio.to_thread(refreshed.wait, 5)

    asyncio.run(run())
    assert threads[0] is not threading.main_thread()


def test_a_key_from_the_environment_never_refreshes_the_keychain(no_env_keys, monkeypatch):
    monkeypatch.setenv("NEXUS_API_KEY", KEY)
    calls = []
    monkeypatch.setattr(session, "refresh_nexus_keychain_key", lambda: calls.append(1))

    async def run():
        async with _session(Config(provider="fake:demo", decider="local"), "dry-run") as (_, s):
            s.require_key("nexus:auto")
            await asyncio.to_thread(lambda: None)

    asyncio.run(run())
    assert calls == []
