"""Unit tests for the Linux PyQt6 desktop client helpers (headless-safe)."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest

LINUX_DESKTOP_DIR = Path(__file__).resolve().parent.parent / "clients" / "linux" / "desktop"
if str(LINUX_DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(LINUX_DESKTOP_DIR))


def test_map_key_combo_aliases() -> None:
    from freefall_app.x11_native import _map_key_combo

    assert _map_key_combo("win") == "Super_L"
    assert _map_key_combo("ctrl+shift+t") == "Control_L+Shift_L+t"
    assert _map_key_combo("enter") == "Return"
    assert _map_key_combo("esc") == "Escape"


def test_binary_frame_header_layout() -> None:
    hdr = struct.Struct(">BdI")
    assert hdr.size == 13
    kind, ts, seq = hdr.unpack(hdr.pack(1, 12.5, 42))
    assert (kind, ts, seq) == (1, 12.5, 42)


def test_provider_lookup_and_speech_models() -> None:
    pytest.importorskip("PyQt6")
    pytest.importorskip("mss")
    from freefall_app.state import LOCAL_SPEECH_MODELS, provider_named

    assert provider_named("openai").name == "OpenAI"
    assert provider_named("unknown-provider").name == "Demo"
    ids = {m["id"] for m in LOCAL_SPEECH_MODELS}
    assert {"parakeet:v3", "canary:180m-flash", "whisper:small", "whisper:turbo"}.issubset(ids)


def test_task_record_and_step_timings() -> None:
    pytest.importorskip("PyQt6")
    pytest.importorskip("mss")
    from freefall_app.state import Step, TaskRecord

    step = Step(id="c1", line='open "VS Code"', text='open "VS Code"', see=10.0, send=20.0, think=30.0, act=5.0)
    assert step.total_ms == 65.0
    rec = TaskRecord(
        id="t1", title="Open VS Code", state="done", started=100.0, ended=102.5, mode="drive", steps=[step]
    )
    assert rec.landed is True
    assert rec.duration == 2.5
