"""The Windows Start-menu launcher (clients/windows/packaging/freefall.cmd)
must hand the task to the client intact (#1061) without cmd.exe's 1023-char
`set /p` limit (#1292). cmd.exe cannot run here, so the tests do what the
launcher does: extract the bundled-Python one-liner the .cmd runs, feed it
real lines, and check what a fake client receives. The Windows-side encoding
of the argument is `subprocess.list2cmdline` (what Python uses on Windows),
checked against a CommandLineToArgvW implementation."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

CMD = Path(__file__).resolve().parent.parent / "clients" / "windows" / "packaging" / "freefall.cmd"


def parse_windows_args(command_line: str) -> list[str]:
    """CommandLineToArgvW's rules for one program invocation: quotes toggle,
    a quote preceded by backslashes is literal when their count is odd, and
    2n backslashes before a quote collapse to n."""
    args: list[str] = []
    cur: list[str] = []
    in_quotes = False
    i, n = 0, len(command_line)
    pending_bs = 0
    started = False
    while i < n:
        ch = command_line[i]
        if ch == "\\":
            pending_bs += 1
            i += 1
            continue
        if ch == '"':
            cur.append("\\" * (pending_bs // 2))
            if pending_bs % 2:
                cur.append('"')
            else:
                in_quotes = not in_quotes
            pending_bs = 0
            i += 1
            started = True
            continue
        cur.append("\\" * pending_bs)
        pending_bs = 0
        if ch in " \t" and not in_quotes:
            if cur or started:
                args.append("".join(cur))
                cur, started = [], False
            i += 1
            continue
        cur.append(ch)
        started = True
        i += 1
    cur.append("\\" * pending_bs)
    if cur or started:
        args.append("".join(cur))
    return args


def launcher_python_code() -> str:
    """The -c one-liner the launcher runs with the bundled Python."""
    m = re.search(r'python\.exe" -I -B -c "([^"]+)"', CMD.read_text())
    assert m, "launcher must read the task with bundled python -I -B -c"
    return m.group(1)


def run_launcher(task: str, tmp_path) -> tuple[int, str]:
    """Feed `task` to the launcher's Python code with a fake client that
    records its argv. Returns (exit code, recorded --text argument)."""
    code = launcher_python_code()
    fake = tmp_path / "fake_client.py"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "assert sys.argv[1] == '--text'\n"
        "print(json.dumps(sys.argv[2]))\n"
    )
    fake.chmod(0o755)  # the real client is an .exe; the fake must be runnable
    proc = subprocess.run(
        [sys.executable, "-c", code, str(fake)],
        input=task + "\n",
        capture_output=True,
        text=True,
    )
    recorded = proc.stdout.strip().strip('"') if proc.returncode == 0 else ""
    # json.dumps escapes non-ASCII by default only with ensure_ascii; default
    # is True, so decode via json instead of raw strip for exactness.
    if proc.returncode == 0:
        import json

        recorded = json.loads(proc.stdout)
    return proc.returncode, recorded


def test_launcher_passes_the_task_intact(tmp_path):
    for text in (
        "open C:\\",
        'open "C:\\Windows\\Temp\\"',
        'say "hi" & pause',
        "dir a\\\\",
        "unicode \u00e9\u4e2d \U0001f600",
        "click the ^ button | or & more %PATH% stays literal",
        "x" * 5000,  # well past cmd's 1023-char set /p limit (#1292)
    ):
        code, recorded = run_launcher(text, tmp_path)
        assert code == 0, (text[:40], code)
        assert recorded == text, repr(text[:60])


def test_launcher_reasks_on_blank_or_quote_only_input(tmp_path):
    """Blank, whitespace and quote-only lines exit 2 (the .cmd's
    `if errorlevel 2 if not errorlevel 3 goto ask` re-asks) instead of
    sending an empty --text the client rejects."""
    for text in ("", "   ", '"', '""', '" "'):
        code, recorded = run_launcher(text, tmp_path)
        assert code == 2, (repr(text), code)
        assert recorded == ""


def test_windows_argument_encoding_roundtrips():
    """What the launcher's subprocess.run([client, '--text', t]) will build on
    Windows (list2cmdline) must parse back to the same text under
    CommandLineToArgvW - the encoding cmd.exe itself can no longer corrupt,
    because cmd never sees the text."""
    for text in (
        "open C:\\",
        'open "C:\\Windows\\Temp\\"',
        "trailing backslash \\",
        'a "b" c',
        "tab\there",
        "unicode \u4e2d",
    ):
        line = "C:\\client.exe --text " + subprocess.list2cmdline([text])
        assert parse_windows_args(line)[2] == text, repr(text)


def test_launcher_reads_via_python_not_set_p():
    src = CMD.read_text()
    # No set /p read (1023-char cap) and no cmd-side escaping loop: the
    # bundled Python reads the console line and builds the client's argv.
    assert 'set /p "TASK=' not in src
    assert ":escape_task" not in src and ":escape_one" not in src
    assert '<nul set /p "=What should Freefall do? "' in src
    assert '-I -B -c "' in src
    assert "if errorlevel 2 if not errorlevel 3 goto ask" in src
