"""Packaging-specific regression tests; actual frozen EXEs are gated by windows-smoke.py."""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from freefall import cli

ROOT = Path(__file__).resolve().parents[1]


def load_smoke():
    spec = importlib.util.spec_from_file_location("freefall_windows_smoke", ROOT / "scripts" / "windows-smoke.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_doctor_does_not_report_headless_desktop_as_usable(monkeypatch):
    monkeypatch.setattr(cli, "_windows_desktop_probe", lambda: (False, "non-interactive fixture"))
    monkeypatch.setattr(cli, "_windows_microphone_privacy", lambda: ("DENIED", "desktop microphone blocked"))
    # Device import must not bypass an explicit privacy denial.
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    rows = {name: (status, detail) for name, status, detail in cli._perm_checks_windows()}
    for name in ("Interactive desktop", "Displays", "Screen capture", "Input hooks", "Input injection"):
        assert rows[name][0] == "MISSING"
    assert rows["Microphone"][0] == "DENIED"


def test_doctor_opens_but_does_not_start_or_read_microphone(monkeypatch):
    calls = []

    class Stream:
        def __init__(self, **kwargs):
            calls.append(("open", kwargs))

        def start(self):
            pytest.fail("doctor must not start recording")

        def read(self, *args):
            pytest.fail("doctor must not read audio")

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(cli, "_windows_desktop_probe", lambda: (False, "fixture"))
    monkeypatch.setattr(cli, "_windows_microphone_privacy", lambda: ("unknown", "no consent registry value"))
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(
        query_devices=lambda **kwargs: {"name": "fixture microphone"},
        check_input_settings=lambda **kwargs: calls.append(("check", kwargs)), RawInputStream=Stream))
    rows = {name: (status, detail) for name, status, detail in cli._perm_checks_windows()}
    assert rows["Microphone privacy"][0] == "unknown"
    assert rows["Microphone"][0] == "ok"
    assert [call[0] for call in calls] == ["check", "open", "close"]
    assert calls[1][1]["dtype"] == "int16"


def test_windows_microphone_policy_force_allow_is_reported(monkeypatch):
    opened = []

    class Key:
        def __enter__(self):
            opened.append(self)
            return self

        def __exit__(self, *args):
            return False

    class Registry:
        HKEY_LOCAL_MACHINE = 1
        HKEY_CURRENT_USER = 2

        @staticmethod
        def OpenKey(hive, key):
            if hive == 1 and key.endswith("AppPrivacy"):
                return Key()
            raise FileNotFoundError

        @staticmethod
        def QueryValueEx(handle, field):
            return 1, 1  # ForceAllow.

    monkeypatch.setitem(sys.modules, "winreg", Registry)
    status, _detail = cli._windows_microphone_privacy()
    assert status == "allowed"


def test_doctor_treats_device_open_failure_as_missing(monkeypatch):
    monkeypatch.setattr(cli, "_windows_desktop_probe", lambda: (False, "fixture"))
    monkeypatch.setattr(cli, "_windows_microphone_privacy", lambda: ("allowed", "fixture"))

    def fail(**kwargs):
        raise OSError("privacy/device denied")

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(
        query_devices=lambda **kwargs: {"name": "fixture microphone"},
        check_input_settings=lambda **kwargs: None, RawInputStream=fail))
    rows = {name: (status, detail) for name, status, detail in cli._perm_checks_windows()}
    assert rows["Microphone"][0] == "MISSING"
    assert "privacy/device denied" in rows["Microphone"][1]


def test_smoke_environment_isolated_from_model_and_user_config(monkeypatch, tmp_path):
    monkeypatch.setenv("FREEFALL_PROVIDER", "cloud:model")
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-reach-smoke")
    monkeypatch.setenv("FREEFALL_CONFIG", "user-config.toml")
    monkeypatch.setenv("PYTHONPATH", "developer-checkout")
    env = load_smoke().offline_environment(tmp_path)
    assert env["FREEFALL_PROVIDER"] == "fake:demo"
    assert env["FREEFALL_DATA_DIR"] == str(tmp_path / "data")
    assert "OPENAI_API_KEY" not in env
    assert "FREEFALL_CONFIG" not in env
    assert "PYTHONPATH" not in env
    assert not any(name.endswith("_API_KEY") for name in env)
    assert "SYSTEMROOT" in env


def test_smoke_distinguishes_task_republish_from_second_completed_turn(monkeypatch, tmp_path):
    smoke = load_smoke()
    commands = []
    incoming: queue.Queue = queue.Queue()

    class Output:
        def __iter__(self):
            while (line := incoming.get()) is not None:
                yield line

        def close(self):
            pass

    def event(task):
        import json
        return json.dumps(dict(type="protocol", event=dict(type="task.updated", data=dict(task_id=task, state="done")))) + "\n"

    class Input:
        def write(self, text):
            import json
            message = json.loads(text)
            commands.append(message)
            if message["type"] == "start":
                incoming.put('{"type":"ready"}\n')
                incoming.put(event(1))
                incoming.put(event(1))  # Existing tasks are republished; this is not turn 2.
            elif message["type"] == "text":
                incoming.put(event(2))
            elif message["type"] == "shutdown":
                incoming.put(None)

        def flush(self):
            pass

        def close(self):
            pass

    class Process:
        def __init__(self, *args, **kwargs):
            self.stdin, self.stdout, self.stderr = Input(), Output(), io.StringIO()
            self.returncode = None

        def poll(self):
            return self.returncode

        def wait(self, timeout=None):
            self.returncode = 0
            return 0

        def kill(self):
            self.returncode = -1

    monkeypatch.setattr(smoke.subprocess, "Popen", Process)
    result = smoke.worker_demo(tmp_path / "worker.exe", tmp_path, {}, 5)
    assert result["ok"] is True
    assert result["tasks_completed"] == 2
    assert [command["type"] for command in commands] == ["start", "text", "shutdown"]


def test_smoke_worker_demo_cleans_up_after_pipe_and_reap_failures(monkeypatch, tmp_path):
    smoke = load_smoke()
    cleanup = []

    class Input:
        def write(self, text):
            cleanup.append("stdin.write")
            raise BrokenPipeError("worker closed stdin")

        def flush(self):
            cleanup.append("stdin.flush")

        def close(self):
            cleanup.append("stdin.close")
            raise BrokenPipeError("worker closed stdin")

    class Output:
        def __init__(self, name):
            self.name = name

        def __iter__(self):
            return iter(())

        def close(self):
            cleanup.append(self.name + ".close")

    class Process:
        def __init__(self, *args, **kwargs):
            self.stdin = Input()
            self.stdout = Output("stdout")
            self.stderr = Output("stderr")
            self.returncode = None

        def poll(self):
            return None

        def kill(self):
            cleanup.append("kill")
            raise OSError("kill failed")

        def wait(self, timeout=None):
            cleanup.append("wait")
            raise subprocess.TimeoutExpired("worker", timeout)

    monkeypatch.setattr(smoke.subprocess, "Popen", Process)
    result = smoke.worker_demo(tmp_path / "worker.exe", tmp_path, {}, 0.01)
    assert result["ok"] is False
    assert result["exit_code"] is None
    assert any("stdin failed" in error for error in result["errors"])
    assert "stdin.close" in cleanup
    assert "kill" in cleanup
    assert "wait" in cleanup
    assert "stdout.close" in cleanup and "stderr.close" in cleanup


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell packaging script is Windows-only")
def test_build_script_removes_stale_archive_when_a_gate_fails(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copyfile(ROOT / "scripts" / "build-windows.ps1", scripts / "build-windows.ps1")
    fake_python = tmp_path / ".venv" / "Scripts" / "python.exe"
    fake_python.parent.mkdir(parents=True)
    shutil.copyfile(
        Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "whoami.exe",
        fake_python,
    )
    dist = tmp_path / "dist"
    dist.mkdir()
    archive = dist / "Freefall-Windows-x64.zip"
    checksum = dist / "Freefall-Windows-x64.zip.sha256"
    archive.write_bytes(b"stale package")
    checksum.write_text("stale checksum\n", encoding="utf-8")

    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(scripts / "build-windows.ps1"),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert completed.returncode != 0
    assert not archive.exists()
    assert not checksum.exists()
    report = json.loads((dist / "Windows-build.json").read_text(encoding="utf-8"))
    assert report["ok"] is False
    assert report["steps"][0]["exit_code"] != 0
    assert (dist / "Windows-interpreter.log").is_file()
