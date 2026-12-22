"""`freefall doctor` and `freefall serve` on a Linux brain: no macOS
permission checks or System Settings fixes; the Linux client captures and acts."""

import errno
from types import SimpleNamespace

import pytest

from freefall import cli, platforms
from freefall.cli import main


@pytest.fixture
def on_linux(monkeypatch):
    monkeypatch.setattr(platforms, "sys", SimpleNamespace(platform="linux"))


@pytest.fixture
def on_mac(monkeypatch):
    monkeypatch.setattr(platforms, "sys", SimpleNamespace(platform="darwin"))


def test_local_platform_names_linux(monkeypatch):
    for host, name in (("linux", "linux"), ("darwin", "macos"), ("win32", "windows")):
        monkeypatch.setattr(platforms, "sys", SimpleNamespace(platform=host))
        assert platforms.local_platform() == name
        assert platforms.resolve_platform(None) == name


def _doctor_without_macos_checks(monkeypatch):
    async def no_local(cfg):
        return []

    monkeypatch.setattr(cli, "_perm_checks_macos", lambda: pytest.fail("no macOS permission checks on Linux"))
    monkeypatch.setattr(cli, "app_selection", lambda *a, **k: pytest.fail("no Freefall.app lookup on Linux"))
    monkeypatch.setattr(cli, "_print_displays", lambda: pytest.fail("the Linux client reads the displays"))
    # One line per report item, so the checks below read whole phrases.
    monkeypatch.setenv("COLUMNS", "400")
    monkeypatch.setattr(cli, "_local_servers", no_local)
    monkeypatch.setattr(cli, "_port_open", lambda *a: False)
    monkeypatch.setattr(cli, "pointer_check", lambda cfg: ("off", None))
    monkeypatch.setattr(cli, "voice_check", lambda cfg: ("fake", None))
    monkeypatch.setattr(cli, "chatgpt_plan_check", lambda cfg: ("none", None))


def test_doctor_on_linux_skips_macos_permissions(on_linux, monkeypatch, capsys):
    for env in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    _doctor_without_macos_checks(monkeypatch)
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "the Linux client captures and acts" in out and "make appimage-linux" in out
    for mac in ("Quartz", "Accessibility", "System Settings", "Freefall.app", "Permissions (granted"):
        assert mac not in out, mac
    assert "not running (start with freefall serve, or run the AppImage)" in out
    assert "No model is reachable" in out


def test_doctor_all_good_on_linux_points_to_serve_not_run(on_linux, monkeypatch, capsys):
    # `freefall run` captures with Quartz: on Linux the next step is the client.
    _doctor_without_macos_checks(monkeypatch)
    monkeypatch.setattr(cli, "doctor_fixes", lambda *a, **k: [])
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "All good. Start the brain with freefall serve and connect the Linux client" in out
    assert "freefall run" not in out


def test_doctor_no_model_on_linux_points_to_serve_not_run(on_linux, monkeypatch, capsys):
    # The no-model fix agrees with the success line: no `freefall run` demo on Linux.
    for env in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    _doctor_without_macos_checks(monkeypatch)
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "No model is reachable" in out
    assert "To try it with no model at all: freefall serve --provider fake:demo and connect the Linux client" in out
    assert "freefall run" not in out


def test_doctor_all_good_on_a_mac_still_suggests_a_dry_run(on_mac, monkeypatch, capsys):
    _doctor_without_macos_checks(monkeypatch)
    monkeypatch.setattr(cli, "_perm_checks_macos", lambda: [])
    monkeypatch.setattr(cli, "app_selection", lambda *a, **k: (None, None))
    monkeypatch.setattr(cli, "_print_displays", lambda: None)
    monkeypatch.setattr(cli, "doctor_fixes", lambda *a, **k: [])
    assert main(["doctor"]) == 0
    assert 'freefall run --text "open the Downloads folder"' in capsys.readouterr().out


def test_serve_busy_port_hint_uses_ss_on_linux(on_linux, monkeypatch, capsys):
    import freefall.server as server

    async def busy(*args, **kwargs):
        raise OSError(errno.EADDRINUSE, "address already in use")

    monkeypatch.setattr(server, "serve", busy)
    assert main(["serve", "--port", "8799", "--provider", "fake:demo"]) == 2
    err = capsys.readouterr().err
    assert "ss -ltnp 'sport = :8799'" in err and "lsof" not in err


def _no_keys(monkeypatch):
    for env in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(env, raising=False)


def test_model_fixes_use_the_doctor_platform_resolver(on_linux, monkeypatch):
    # A Windows test runner: only `platforms.sys` says Linux. The hint follows
    # local_platform(), like doctor does, not the runner's own sys.platform.
    _no_keys(monkeypatch)
    monkeypatch.setattr(cli.sys, "platform", "win32")
    fixes = cli.doctor_fixes([], set(), set(), cli._config_from_args(cli.build_parser().parse_args(["doctor"])))
    (fix,) = [f for f in fixes if "No model is reachable" in f]
    assert "freefall serve --provider fake:demo and connect the Linux client" in fix
    assert "freefall run" not in fix and "$env:" not in fix


def test_doctor_on_linux_with_port_busy_does_not_claim_a_brain(on_linux, monkeypatch, capsys):
    # A TCP connect shows only that 8765 is taken: say so, and send the demo to another port.
    _no_keys(monkeypatch)
    _doctor_without_macos_checks(monkeypatch)
    monkeypatch.setattr(cli, "_port_open", lambda *a: True)
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "Port 127.0.0.1:8765: in use (a brain, or another program; check with: ss -ltnp 'sport = :8765')" in out
    assert "Brain on 127.0.0.1:8765: running" not in out
    words = " ".join(out.split())  # numbered fixes wrap at a fixed width
    assert (
        "freefall serve --port 8766 --provider fake:demo and connect the Linux client "
        "with --brain ws://127.0.0.1:8766/v1/session" in words
    )


def test_doctor_all_good_on_linux_with_port_busy(on_linux, monkeypatch, capsys):
    _doctor_without_macos_checks(monkeypatch)
    monkeypatch.setattr(cli, "_port_open", lambda *a: True)
    monkeypatch.setattr(cli, "doctor_fixes", lambda *a, **k: [])
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "All good. Port 8765 is in use: if your brain has it, connect the Linux client" in out
    assert "freefall serve --port 8766" in out and "freefall-linux --brain ws://127.0.0.1:8766/v1/session" in out
    assert "Start the brain with freefall serve and" not in out
