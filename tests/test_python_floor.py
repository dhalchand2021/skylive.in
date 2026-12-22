"""Python 3.11.0 to 3.11.4 match possessive groups wrongly (gh-106052), and the
safety gate then allows commands it must deny. Those versions are refused at
install, and by the gate itself in an environment made before the floor rose."""

import importlib.util
import re
import tomllib
from pathlib import Path

import pytest

from freefall.safety import gate

ROOT = Path(__file__).resolve().parents[1]


def test_the_install_floor_excludes_the_broken_versions():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["requires-python"] == ">=3.11.5"


def test_the_gate_does_not_load_on_a_broken_re(monkeypatch):
    spec = importlib.util.spec_from_file_location("freefall.safety._gate_copy", gate.__file__)
    monkeypatch.setattr(re, "search", lambda *args, **kwargs: None)
    with pytest.raises(RuntimeError) as refused:
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
    assert "3.11.5" in str(refused.value)


@pytest.mark.parametrize("text", ["powershell -w hidden -enc SQBFAFgA", "powershell -ec SQBFAFgA"])
def test_a_switch_before_an_encoded_command_is_denied(text):
    assert gate.windows_deny(text)
