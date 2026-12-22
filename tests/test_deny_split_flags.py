"""DENY_TEXT must not depend on how the arguments are arranged.

`rm -rf x` is denied. `rm -r -f x` is the same command and was not, on the
two platforms where `rm` is the real command: both alternations required the
r and the f inside one option token. `dd if=... of=...` is denied and
`dd of=... if=...` is the same disk wipe with the arguments swapped.
"""

from __future__ import annotations

import time

import pytest

from freefall.safety.gate import SafetyGate
from brain_host import as_brain_host

DENIED = [
    "rm -rf /Users/me/Documents",
    "rm -r -f /Users/me/Documents",
    "rm -f -r /",
    "rm -R -f ~",
    "rm --recursive --force ~/Documents",
    "rm --force --recursive ~/Documents",
    "rm -r -i -f ~/Documents",
    "dd if=/dev/zero of=/dev/disk0",
    "dd of=/dev/disk0 if=/dev/zero",
]

# Ordinary commands and prose that must stay allowed: one of recursive or
# force alone is not the pair, and a long option that merely contains the
# letter is not the option.
ALLOWED = [
    "rm notes.txt",
    "rm -i notes.txt",
    "rm -r build",
    "rm -f stale.lock",
    "rm --preserve-root -f x",
    "please format the report",
    "dd of=/tmp/out.img bs=1m",
]


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


@pytest.mark.parametrize("platform", ["macos", "linux"])
@pytest.mark.parametrize("text", DENIED)
def test_every_spelling_is_denied(platform, text):
    gate = SafetyGate(decider=None, platform=platform)
    verdict = gate.text_rules(text)
    assert verdict is not None and verdict.action == "deny", f"{text!r} was not denied on {platform}"


@pytest.mark.parametrize("platform", ["macos", "linux"])
@pytest.mark.parametrize("text", ALLOWED)
def test_ordinary_commands_are_untouched(platform, text):
    gate = SafetyGate(decider=None, platform=platform)
    assert gate.text_rules(text) is None, f"{text!r} was denied on {platform}"


def test_a_long_option_run_stays_linear():
    """The option run between the two is bounded, so a typed line full of
    options cannot try every split. The file budgets about 10 ms for the
    slowest input at the typed-line cap."""
    gate = SafetyGate(decider=None, platform="macos")
    text = "rm " + "-r " * (4000 // 3)
    start = time.perf_counter()
    gate.text_rules(text)
    assert (time.perf_counter() - start) < 1.0
