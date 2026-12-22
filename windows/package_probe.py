"""Offline dependency gate executed inside the frozen worker, without input/audio output."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys


def main(report: str) -> int:
    result = {"frozen": bool(getattr(sys, "frozen", False)), "checks": {}, "optional": {}}
    checks = result["checks"]
    try:
        import ctypes
        import tkinter
        import mss
        import comtypes.client
        import comtypes.client.dynamic
        import sounddevice as sd
        import uiautomation as uia
        from freefall.windows_audio import probe
        from freefall.cli import _perm_checks_windows

        checks["imports"] = True
        checks["numpy_absent"] = importlib.util.find_spec("numpy") is None
        checks["raw_stream_classes"] = all(hasattr(sd, name) for name in ("RawStream", "RawInputStream", "RawOutputStream"))
        version, description = sd.get_portaudio_version()
        checks["portaudio"] = version > 0
        result["portaudio"] = description
        result["portaudio_library"] = sd._libname
        native = Path(uia.__file__).parent / "bin" / "UIAutomationClient_VC140_X64.dll"
        library = ctypes.WinDLL(str(native))
        checks["uia_native"] = bool(library._handle)
        checks["com_in_memory"] = comtypes.client.gen_dir is None
        voice = comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)
        result["sapi_voice_count"] = int(voice.GetVoices().Count)
        checks["sapi_com"] = True
        del voice
        result["optional"]["audio"] = probe(open_devices=True)
        result["optional"]["doctor"] = _perm_checks_windows()
        try:
            result["optional"]["uia_root_type"] = int(uia.GetRootControl().ControlType)
        except Exception as exc:
            result["optional"]["uia_root_error"] = f"{type(exc).__name__}: {exc}"
        checks["numpy_not_loaded"] = "numpy" not in sys.modules
    except Exception as exc:
        checks["error"] = f"{type(exc).__name__}: {exc}"
    result["ok"] = all(value is True for value in checks.values()) and bool(checks)
    target = Path(report)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False), flush=True)
    return 0 if result["ok"] else 1
