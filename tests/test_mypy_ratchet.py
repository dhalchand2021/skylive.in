"""The mypy ratchet in the Makefile (make ci-types), run against a fake mypy."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FINISHED = "Found {n} error{s} in 1 file (checked 9 source files)"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not (shutil.which("make") and shutil.which("sh")),
    reason="the Makefile runs on make and a POSIX sh",
)


def ratchet(tmp_path: Path, baseline: str, out: str, rc: int) -> subprocess.CompletedProcess[str]:
    tools = tmp_path / "bin"
    tools.mkdir()
    printed = tools / "out.txt"
    printed.write_text(out)
    fake = tools / "mypy"
    fake.write_text(f'#!/bin/sh\ncat "{printed}"\nexit {rc}\n')
    fake.chmod(0o755)
    ceiling = tmp_path / "baseline.txt"
    ceiling.write_text(baseline)
    args = [f"TPY={tools}", "PY=python3", f"MYPY_BASELINE={ceiling}"]
    env = {k: v for k, v in os.environ.items() if not k.startswith("MAKE")}
    return subprocess.run(
        ["make", "-s", "-o", "tools-python", "-o", "venv", "ci-types", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )


def errors(n: int) -> str:
    lines = [f"src/freefall/m.py:{i}: error: wrong  [assignment]" for i in range(1, n + 1)]
    return "\n".join([*lines, FINISHED.format(n=n, s="" if n == 1 else "s")]) + "\n"


def test_at_the_ceiling_passes(tmp_path):
    r = ratchet(tmp_path, "2\n", errors(2), 1)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "at the ceiling" in r.stdout


def test_fewer_passes_and_says_lower_it(tmp_path):
    r = ratchet(tmp_path, "3\n", errors(2), 1)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "down from 3" in r.stdout


def test_no_errors_passes(tmp_path):
    r = ratchet(tmp_path, "0\n", "Success: no issues found in 9 source files\n", 0)
    assert r.returncode == 0, r.stdout + r.stderr


def test_more_fails(tmp_path):
    r = ratchet(tmp_path, "1\n", errors(2), 1)
    assert r.returncode != 0
    assert "more than the 1" in r.stdout


@pytest.mark.parametrize("baseline", ["", "\n", "about 134\n", "1 34\n", "-1\n"])
def test_a_baseline_that_isnt_one_number_fails(tmp_path, baseline):
    r = ratchet(tmp_path, baseline, errors(0), 0)
    assert r.returncode != 0
    assert "must hold one whole number" in r.stdout


def test_a_run_stopped_early_fails_even_with_a_low_count(tmp_path):
    out = (
        "src/freefall/m.py:2: error: Unexpected EOF while parsing  [syntax]\n"
        "Found 1 error in 1 file (errors prevented further checking)\n"
    )
    r = ratchet(tmp_path, "134\n", out, 2)
    assert r.returncode != 0
    assert "did not finish (exit 2)" in r.stdout
    assert "down from" not in r.stdout


def test_a_crash_with_a_summary_line_still_fails(tmp_path):
    r = ratchet(tmp_path, "134\n", errors(1), 2)
    assert r.returncode != 0
    assert "did not finish" in r.stdout


def test_output_without_a_summary_fails(tmp_path):
    r = ratchet(tmp_path, "134\n", "Traceback (most recent call last):\nKeyError: 'x'\n", 1)
    assert r.returncode != 0
    assert "did not finish" in r.stdout
