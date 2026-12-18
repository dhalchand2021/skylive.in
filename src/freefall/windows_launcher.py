"""Prompt loop for the Windows Start-menu launcher (freefall.cmd).

cmd.exe's `set /p` returns at most 1023 characters per Enter from a real
console and leaves the remainder in the console input buffer to run as a
second task (public #1292, #1326, #1066). Reading each line with the bundled
Python instead reads complete lines of any length and invokes the client via
CreateProcessW with exact CommandLineToArgvW quoting (preserving quotes,
trailing backslashes, shell metacharacters, tabs, and Unicode).
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import TextIO

PROMPT = "What should Freefall do? "


def build_argv(client: str, task: str) -> list[str]:
    """Client arguments for one task: dry-run stays the client default."""
    return [client, "--text", task]


def _run_client(argv: list[str], *, inherit_stdin: bool) -> int:
    # Disconnect redirected stdin so a child process cannot consume queued
    # lines; on a real interactive console, inherit stdin.
    stdin = None if inherit_stdin else subprocess.DEVNULL
    return subprocess.run(argv, stdin=stdin, check=False).returncode


def prompt_loop(
    client: str,
    *,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    runner: Callable[[list[str]], int] | None = None,
) -> int:
    """Prompt for tasks until EOF or Ctrl+C, running each non-blank line as
    one `--text` call to `client`."""
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    err_stream = sys.stderr if stderr is None else stderr
    run: Callable[[list[str]], int]
    if runner is None:
        inherit = bool(getattr(in_stream, "isatty", lambda: False)())

        def _default_run(argv: list[str]) -> int:
            return _run_client(argv, inherit_stdin=inherit)

        run = _default_run
    else:
        run = runner

    while True:
        try:
            out_stream.write(PROMPT)
            out_stream.flush()
            line = in_stream.readline()
        except KeyboardInterrupt:
            out_stream.write("\n")
            out_stream.flush()
            return 130
        if not line:
            return 0
        task = line.rstrip("\r\n")
        if not task.strip():
            continue
        try:
            run(build_argv(client, task))
        except KeyboardInterrupt:
            out_stream.write("\n")
            out_stream.flush()
            return 130
        except (OSError, ValueError) as exc:
            err_stream.write(f"error: could not run task: {exc}\n")
            err_stream.flush()
        out_stream.write("\n")
        out_stream.flush()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1 or not args[0]:
        sys.stderr.write("usage: python -m freefall.windows_launcher CLIENT\n")
        return 2
    return prompt_loop(args[0])


if __name__ == "__main__":
    raise SystemExit(main())
