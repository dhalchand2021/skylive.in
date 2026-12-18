"""Verify that an installed Windows MSI's bundled brain and client complete a loopback handshake.

Starts only the installed ``brain\\python\\python.exe`` with ``fake:demo`` and
``--decider local`` inside a fresh temporary profile, then runs the installed
``bin\\freefall-windows.exe --fake`` in connection-check mode (no ``--text``,
no real screen capture, no network). On failure, surfaces redacted tail output
from both the brain and client so CI errors are immediately actionable.
"""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic, sleep

SESSION_LINE_RE = re.compile(r"^session\s+\S+\s+with\s+freefall(?:-brain)?/\S+", re.MULTILINE)
SECRET_RE = re.compile(
    r"(?i)(?:"
    r"authorization\s*:\s*\S+(?:\s+\S+)?"
    r"|bearer\s+\S+"
    r"|sk-[a-z0-9_-]{8,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9_]{16,}"
    r"|(?:token|api[_-]?key|secret|password)\s*[=:]\s*\S+"
    r"|\b[0-9a-f]{48,}\b"
    r")"
)
MAX_BIND_ATTEMPTS = 3
BRAIN_START_TIMEOUT_S = 20.0
CLIENT_TIMEOUT_S = 12.0
DIAGNOSTIC_TAIL_LINES = 25
DIAGNOSTIC_MAX_CHARS = 1500


def unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        return reservation.getsockname()[1]


def scratch_env(home: Path) -> dict[str, str]:
    """Build a minimal isolated Windows environment for the installed binaries.

    Inherits no model keys, discovery overrides, owner tokens, or user profile.
    """
    windows = Path(os.environ.get("SystemRoot") or os.environ["SYSTEMROOT"])
    env = {key: str(home) for key in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP")}
    env.update(
        SystemRoot=str(windows),
        PATH=str(windows / "System32"),
        FREEFALL_DATA_DIR=str(home / "data"),
        FREEFALL_RUNS_DIR=str(home / "runs"),
    )
    return env


def redact_diagnostics(text: str) -> str:
    """Keep only the redacted tail of process output for failure messages."""
    cleaned = text.strip()
    if not cleaned:
        return ""
    lines = cleaned.splitlines()[-DIAGNOSTIC_TAIL_LINES:]
    tail = "\n".join(lines)
    tail = SECRET_RE.sub("<redacted>", tail)
    if len(tail) > DIAGNOSTIC_MAX_CHARS:
        tail = "..." + tail[-DIAGNOSTIC_MAX_CHARS:]
    return tail


def _read_log(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _decode_output(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _format_failure(summary: str, *, brain_log: str = "", client_out: str = "", client_err: str = "") -> str:
    parts = [summary]
    if tail := redact_diagnostics(client_err):
        parts.append(f"client stderr:\n{tail}")
    if tail := redact_diagnostics(client_out):
        parts.append(f"client stdout:\n{tail}")
    if tail := redact_diagnostics(brain_log):
        parts.append(f"brain output:\n{tail}")
    return "\n".join(parts)


def _is_port_in_use(exit_code: int | None, brain_log: str) -> bool:
    if exit_code != 2:
        return False
    lower = brain_log.lower()
    return "already in use" in lower or "10048" in lower


def _stop_brain(brain: subprocess.Popen) -> None:
    """Close stdin for graceful exit_with_app shutdown; force-kill if stalled."""
    stdin = getattr(brain, "stdin", None)
    if stdin is not None:
        try:
            stdin.close()
        except OSError:
            pass
    if brain.poll() is None:
        try:
            brain.wait(timeout=3)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            brain.kill()
        except OSError:
            # Process may have exited between poll() and kill() (WinError 5 / ESRCH).
            pass
    try:
        brain.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _cleanup_dir(path: Path) -> None:
    """Remove scratch directory with brief retries for Windows handle release."""
    for attempt in range(5):
        if not path.exists():
            return
        try:
            shutil.rmtree(path)
            return
        except OSError:
            if attempt < 4:
                sleep(0.1)
    shutil.rmtree(path, ignore_errors=True)


def wait_for_ready(brain: subprocess.Popen, control: Path, log_path: Path, listen_marker: str) -> None:
    deadline = monotonic() + BRAIN_START_TIMEOUT_S
    while monotonic() < deadline:
        if (code := brain.poll()) is not None:
            log_text = _read_log(log_path)
            if _is_port_in_use(code, log_text):
                raise _PortInUseError(log_text)
            raise RuntimeError(
                _format_failure(f"installed brain exited before starting (exit {code})", brain_log=log_text)
            )
        # Wait for the control file or the post-bind listening banner; both are
        # written only after the WebSocket and control listeners are bound.
        if control.is_file() or listen_marker in _read_log(log_path):
            return
        sleep(0.1)
    if (code := brain.poll()) is not None:
        log_text = _read_log(log_path)
        if _is_port_in_use(code, log_text):
            raise _PortInUseError(log_text)
        raise RuntimeError(_format_failure(f"installed brain exited before starting (exit {code})", brain_log=log_text))
    raise RuntimeError(_format_failure("installed brain did not start before deadline", brain_log=_read_log(log_path)))


class _PortInUseError(RuntimeError):
    """Internal signal to retry on a fresh loopback port after a TOCTOU bind race."""


def _run_once(python: Path, client: Path, home: Path) -> None:
    blank_config = home / "empty.toml"
    blank_config.touch()
    base_env = scratch_env(home)
    brain_env = {**base_env, "FREEFALL_EXIT_WITH_APP": "1"}
    port = unused_port()
    brain_url = f"ws://127.0.0.1:{port}/v1/session"
    listen_marker = f"brain listening on {brain_url}"
    log_path = home / f"brain-{port}.log"
    control = home / ".freefall" / f"control-{port}.json"

    with log_path.open("w+", encoding="utf-8", errors="replace") as log_file:
        brain = subprocess.Popen(
            [
                str(python),
                "-I",
                "-B",
                "-m",
                "freefall.cli",
                "serve",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--config",
                str(blank_config),
                "--provider",
                "fake:demo",
                "--decider",
                "local",
            ],
            cwd=home,
            env=brain_env,
            stdin=subprocess.PIPE,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
        try:
            wait_for_ready(brain, control, log_path, listen_marker)
            try:
                probe = subprocess.run(
                    [str(client), "--fake", "--brain", brain_url],
                    cwd=home,
                    env=base_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    encoding="utf-8",
                    errors="replace",
                    timeout=CLIENT_TIMEOUT_S,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(
                    _format_failure(
                        "installed client handshake timed out",
                        brain_log=_read_log(log_path),
                        client_out=_decode_output(exc.stdout),
                        client_err=_decode_output(exc.stderr),
                    )
                ) from None
            stdout = probe.stdout or ""
            stderr = probe.stderr or ""
            if probe.returncode or not SESSION_LINE_RE.search(stdout):
                raise RuntimeError(
                    _format_failure(
                        f"installed client did not complete a connection-only handshake (exit {probe.returncode})",
                        brain_log=_read_log(log_path),
                        client_out=stdout,
                        client_err=stderr,
                    )
                )
            if (brain_code := brain.poll()) is not None:
                raise RuntimeError(
                    _format_failure(
                        f"installed brain exited unexpectedly during handshake (exit {brain_code})",
                        brain_log=_read_log(log_path),
                        client_out=stdout,
                        client_err=stderr,
                    )
                )
        finally:
            _stop_brain(brain)


def check(install_dir: Path) -> None:
    python = install_dir / "brain/python/python.exe"
    client = install_dir / "bin/freefall-windows.exe"
    if not python.is_file() or not client.is_file():
        raise RuntimeError("installed brain Python or client is missing")
    home = Path(tempfile.mkdtemp(prefix="freefall-msi-"))
    try:
        last_port_err: _PortInUseError | None = None
        for _ in range(MAX_BIND_ATTEMPTS):
            try:
                _run_once(python, client, home)
                return
            except _PortInUseError as exc:
                last_port_err = exc
        raise RuntimeError(
            _format_failure(
                f"installed brain hit port collision on {MAX_BIND_ATTEMPTS} consecutive attempts",
                brain_log=str(last_port_err or ""),
            )
        )
    finally:
        _cleanup_dir(home)


def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 2:
        print("usage on Windows: check_installed_brain.py <installed Freefall folder>", file=sys.stderr)
        return 2
    try:
        check(Path(sys.argv[1]).resolve(strict=True))
    except (OSError, RuntimeError, subprocess.TimeoutExpired, KeyError) as exc:
        print(f"installed brain readiness failed: {exc}", file=sys.stderr)
        return 1
    print("installed brain and client: loopback --fake handshake verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
