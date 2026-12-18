"""The Linux desk client is Linux only (GNOME, PipeWire, /proc); its tests need no desktop, network or model."""

from __future__ import annotations

import sys

import brain_host
import pytest

collect_ignore_glob = [] if sys.platform.startswith("linux") else ["test_*.py"]


@pytest.fixture(autouse=True)
def linux_brain(monkeypatch):
    """The gate here is always the Linux one (tests/conftest.py wants that said)."""
    brain_host.as_brain_host(monkeypatch, "linux")
