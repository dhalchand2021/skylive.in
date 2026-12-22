"""mypy's error count, and a failure when mypy could not run at all.

    python3 scripts/ci/mypy_count.py -- <command...>

mypy exits 0 with no errors, 1 when it found some, and 2 or more when it could
not run: a broken config, an import it cannot find, a crashed plugin. A process
killed by a signal is the same case from the other side: Python reports it as a
negative status (-15 for SIGTERM), which is never a count of anything. Counting
the `: error:` lines alone prints "0 error(s)" for that last case, which reads
like a clean run that never happened. This counts the lines and fails on a run
that could not happen. The count itself stays report only: `make ci-types` does
not gate on it yet.
"""

from __future__ import annotations

import subprocess
import sys


def count_errors(output: str) -> int:
    """The lines mypy marks as errors. Its notes and summary lines are not errors."""
    return sum(1 for line in output.splitlines() if ": error:" in line)


def report(command: list[str]) -> int:
    try:
        result = subprocess.run(command, capture_output=True, text=True)
    except FileNotFoundError:
        print(f"mypy did not run: {command[0]} is not here", file=sys.stderr)
        return 1
    output = result.stdout + result.stderr
    if result.returncode not in (0, 1):  # 0: clean, 1: errors found, anything else: it did not run
        tail = "\n".join(output.splitlines()[-20:])
        if tail:
            print(tail, file=sys.stderr)
        print(
            f"mypy did not run (exit {result.returncode}), so its error count means nothing",
            file=sys.stderr,
        )
        return 1
    print(f"mypy (report only, not a gate yet): {count_errors(output)} error(s) in src/")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] != "--":
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    return report(argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
