"""doctor answers the capture flags it accepts.

`doctor` took `--capture-backend` and `--exclude-app` through `common()` and
used neither: it listed every display and said nothing about the backend, so
`freefall doctor --capture-backend mss` looked like it had checked the backend
and had not. `freefall run` honours both, so the same flags answered on one
command and not the other.
"""

import pytest

from freefall.cli import main


class _Backend:
    name = "mss"


@pytest.fixture
def quiet_doctor(monkeypatch):
    monkeypatch.setattr("freefall.cli._perm_checks", lambda: [])


def test_doctor_names_the_backend_it_would_use(monkeypatch, capsys, quiet_doctor):
    seen = {}

    def make(prefer="auto", exclude_bundle_ids=None):
        seen["prefer"] = prefer
        return _Backend()

    monkeypatch.setattr("freefall.capture.backends.make_backend", make)
    assert main(["doctor", "--capture-backend", "mss"]) == 0
    out = capsys.readouterr().out
    assert "Capture backend: mss (chosen)" in out
    assert seen["prefer"] == "mss"


def test_doctor_says_when_the_chosen_backend_is_unavailable(monkeypatch, capsys, quiet_doctor):
    def make(prefer="auto", exclude_bundle_ids=None):
        raise RuntimeError("sck is macOS-only; use --capture-backend mss on Windows")

    monkeypatch.setattr("freefall.capture.backends.make_backend", make)
    # A doctor that reports a problem still exits 0: it ran, it just found this.
    assert main(["doctor", "--capture-backend", "sck"]) == 0
    assert "Capture backend: sck is unavailable: sck is macOS-only" in capsys.readouterr().out


def test_doctor_counts_the_apps_it_hides_from_capture(monkeypatch, capsys, quiet_doctor):
    monkeypatch.setattr(
        "freefall.capture.backends.make_backend", lambda prefer="auto", exclude_bundle_ids=None: _Backend()
    )
    assert main(["doctor", "--exclude-app", "com.apple.Mail"]) == 0
    assert "1 app(s) hidden from capture" in capsys.readouterr().out


def test_auto_says_auto(monkeypatch, capsys, quiet_doctor):
    monkeypatch.setattr(
        "freefall.capture.backends.make_backend", lambda prefer="auto", exclude_bundle_ids=None: _Backend()
    )
    assert main(["doctor"]) == 0
    assert "Capture backend: mss (auto)" in capsys.readouterr().out
