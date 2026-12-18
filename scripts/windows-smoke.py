"""Exercise the actual portable EXEs. No cloud model, input injection or audio playback.

The default gate requires a usable interactive desktop. Headless runners fail
with an explicit report instead of silently treating an unstarted GUI as a pass.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def hidden_options() -> dict:
    if sys.platform != "win32":
        return {}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    return {"startupinfo": startup, "creationflags": subprocess.CREATE_NO_WINDOW}


def offline_environment(temporary: Path) -> dict[str, str]:
    # Frozen subprocesses inherit only Windows runtime variables, never model keys or user config.
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP",
               "PROGRAMDATA", "ALLUSERSPROFILE", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH",
               "USERNAME", "COMPUTERNAME", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    appdata, localappdata, profile = temporary / "roaming", temporary / "local", temporary / "profile"
    for directory in (appdata, localappdata, profile):
        directory.mkdir(parents=True, exist_ok=True)
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1", PYTHONUNBUFFERED="1",
               FREEFALL_PROVIDER="fake:demo", FREEFALL_DECIDER="local", FREEFALL_STT="fake:",
               FREEFALL_DATA_DIR=str(temporary / "data"), FREEFALL_RUNS_DIR=str(temporary / "runs"),
               APPDATA=str(appdata), LOCALAPPDATA=str(localappdata), USERPROFILE=str(profile))
    return env

def run_probe(command: list[str], env: dict, cwd: Path, timeout: float) -> dict:
    result = {"command": command, "input": "", "exit_code": None}
    try:
        completed = subprocess.run(command, env=env, cwd=cwd, capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=timeout, **hidden_options())
        result.update(exit_code=completed.returncode, stdout=completed.stdout, stderr=completed.stderr)
    except subprocess.TimeoutExpired:
        result["error"] = f"Process exceeded {timeout:g} seconds and was terminated"
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def protocol_event(message: dict) -> str:
    return str(message.get("event", {}).get("type", "")) if message.get("type") == "protocol" else ""


def worker_demo(worker: Path, temporary: Path, env: dict, timeout: float) -> dict:
    request = dict(type="start", text="show me a dry run", provider="fake:demo", decider="local",
                   mode="dry-run", live=False, drive_consent=False, voice=False, realtime=False,
                   speech=False, keep_alive=True, display=1, capture="screen")
    result = {"command": [str(worker)], "input": [request], "exit_code": None,
              "event_types": [], "protocol_types": [], "tasks_completed": 0, "errors": []}
    process = subprocess.Popen([str(worker)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, cwd=temporary, env=env, text=True,
                               encoding="utf-8", errors="replace", **hidden_options())
    inbox: queue.Queue = queue.Queue()
    errors: list[str] = []
    stdin_closed = False

    def record_error(message: str):
        if message not in result["errors"]:
            result["errors"].append(message)

    def write_message(message: dict) -> bool:
        try:
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
        except (OSError, ValueError) as exc:
            record_error(f"Worker stdin failed: {type(exc).__name__}: {exc}")
            return False
        return True

    def close_stdin():
        nonlocal stdin_closed
        if stdin_closed:
            return
        stdin_closed = True
        try:
            process.stdin.close()
        except (OSError, ValueError) as exc:
            record_error(f"Worker stdin close failed: {type(exc).__name__}: {exc}")

    def kill_process():
        try:
            process.kill()
        except OSError as exc:
            record_error(f"Worker kill failed: {type(exc).__name__}: {exc}")

    def read_stdout():
        for line in process.stdout:
            inbox.put(line)
        inbox.put(None)

    def read_stderr():
        for line in process.stderr:
            errors.append(line)

    readers = [threading.Thread(target=read_stdout, daemon=True), threading.Thread(target=read_stderr, daemon=True)]
    for reader in readers:
        reader.start()
    deadline = time.monotonic() + timeout
    ready = False
    completed_tasks: set[int] = set()
    pipe_failed = False
    try:
        wrote_start = write_message(request)
        pipe_failed = not wrote_start
        while wrote_start and time.monotonic() < deadline:
            try:
                line = inbox.get(timeout=min(1, max(0.01, deadline - time.monotonic())))
            except queue.Empty:
                continue
            if line is None:
                break
            try:
                message = json.loads(line)
            except ValueError:
                result["errors"].append("Worker emitted a non-JSON stdout line: " + line[:400])
                continue
            kind = message.get("type", "")
            result["event_types"].append(kind)
            if kind == "ready":
                ready = True
            if kind == "error":
                result["errors"].append(str(message.get("message", "Unknown worker error")))
            protocol = protocol_event(message)
            if protocol:
                result["protocol_types"].append(protocol)
            task = message.get("event", {}).get("data", {})
            if protocol == "task.updated" and task.get("state") == "done" and task.get("task_id") not in completed_tasks:
                completed_tasks.add(task["task_id"])
                result["tasks_completed"] = len(completed_tasks)
                if result["tasks_completed"] == 1:
                    # A second turn proves the v1 session stays alive and keeps its task database.
                    followup = {"type": "text", "text": "show me a second dry run"}
                    if not write_message(followup):
                        pipe_failed = True
                        break
                    result["input"].append(followup)
                else:
                    shutdown = {"type": "shutdown"}
                    if write_message(shutdown):
                        result["input"].append(shutdown)
                    else:
                        pipe_failed = True
                    break
        if result["tasks_completed"] < 2:
            record_error("Two offline Demo turns did not finish before the deadline")
        close_stdin()
        try:
            wait_timeout = 1 if pipe_failed else max(1, deadline - time.monotonic())
            result["exit_code"] = process.wait(timeout=wait_timeout)
        except subprocess.TimeoutExpired:
            record_error("Worker failed to exit after shutdown")
            kill_process()
            try:
                result["exit_code"] = process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                record_error("Worker did not exit after being killed")
            except OSError as exc:
                record_error(f"Worker wait failed: {type(exc).__name__}: {exc}")
        except OSError as exc:
            record_error(f"Worker wait failed: {type(exc).__name__}: {exc}")
    finally:
        close_stdin()
        if process.poll() is None:
            kill_process()
            try:
                result["exit_code"] = process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                record_error("Worker did not exit after being killed")
            except OSError as exc:
                record_error(f"Worker wait failed: {type(exc).__name__}: {exc}")
        for reader in readers:
            try:
                reader.join(timeout=2)
            except RuntimeError as exc:
                record_error(f"Worker reader join failed: {type(exc).__name__}: {exc}")
        for name, stream in (("stdout", process.stdout), ("stderr", process.stderr)):
            try:
                stream.close()
            except (OSError, ValueError) as exc:
                record_error(f"Worker {name} close failed: {type(exc).__name__}: {exc}")
    result["stderr"] = "".join(errors)[-8000:]
    result["ready"] = ready
    result["ok"] = ready and result["tasks_completed"] >= 2 and result["exit_code"] == 0 and not result["errors"]
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=60)
    args = parser.parse_args(argv)
    bundle, report_path = args.bundle.resolve(), args.report.resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report = {"bundle": str(bundle), "ok": False, "stages": {}}
    try:
        if sys.platform != "win32":
            raise RuntimeError("Portable EXE smoke tests require Windows")
        gui, worker = bundle / "Freefall.exe", bundle / "FreefallWorker.exe"
        for executable in (gui, worker):
            if not executable.is_file():
                raise FileNotFoundError(executable)
        report["sha256"] = {str(executable): sha256(executable) for executable in (gui, worker)}
        with tempfile.TemporaryDirectory(prefix="freefall-smoke-") as name:
            temporary = Path(name)
            env = offline_environment(temporary)
            native_path = report_path.with_name(report_path.stem + "-native.json")
            native_path.unlink(missing_ok=True)
            native = run_probe([str(worker), "--package-probe", str(native_path)], env, temporary, args.timeout)
            if native_path.is_file():
                native["report"] = json.loads(native_path.read_text(encoding="utf-8"))
            native["ok"] = native["exit_code"] == 0 and native.get("report", {}).get("ok") is True
            report["stages"]["native"] = native
            gui_path = report_path.with_name(report_path.stem + "-gui.json")
            gui_path.unlink(missing_ok=True)
            desktop = run_probe([str(gui), "--self-test", str(gui_path)], env, temporary, args.timeout)
            if gui_path.is_file():
                desktop["report"] = json.loads(gui_path.read_text(encoding="utf-8"))
            desktop["ok"] = (desktop["exit_code"] == 0 and desktop.get("report", {}).get("ui") == "created"
                             and desktop["report"].get("tray_available") is True
                             and bool(desktop["report"].get("overlay")))
            report["stages"]["hidden_gui"] = desktop
            report["stages"]["offline_worker"] = worker_demo(worker, temporary, env, args.timeout)
        report["ok"] = all(stage.get("ok") is True for stage in report["stages"].values())
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for name, stage in report["stages"].items():
        print(f"{name}: {'PASS' if stage.get('ok') else 'FAIL'} (exit {stage.get('exit_code')})")
    if "error" in report:
        print(report["error"])
    print(f"Report: {report_path}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
