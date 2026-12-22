"""Offline tests for Windows prompt hints in planner and Live modes."""

from __future__ import annotations

import importlib
import sys

from freefall.brain.prompt import _platform_prompt


def test_windows_planner_prompt_includes_downloads_and_desktop_hints():
    text = _platform_prompt("windows")
    assert "shell:downloads" in text
    assert "win+d" in text
    assert "Save image as..." in text
    assert "shell:downloads" not in _platform_prompt("macos")


def test_windows_live_prompt_includes_right_click_and_tips(monkeypatch):
    import freefall.live.agent as agent

    monkeypatch.setattr(sys, "platform", "win32")
    importlib.reload(agent)
    try:
        assert 'click @"target" right' in agent.LIVE_PROMPT
        assert "shell:downloads" in agent.LIVE_PROMPT
        assert "Set as" in agent.LIVE_PROMPT
    finally:
        monkeypatch.undo()
        importlib.reload(agent)
