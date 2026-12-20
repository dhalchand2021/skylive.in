#!/usr/bin/env python3
"""Audit every pinned requirement, including multiple versions of one package.

`pip-audit` rejects a requirements file that contains two versions of the same
distribution. Freefall deliberately keeps different ONNX Runtime versions for
different CPU/OS markers, so audit the ordinary requirements together and each
duplicate version separately. No pin is skipped.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path


def audit(pins: Path, work: Path) -> None:
    lines = [line.strip() for line in pins.read_text(encoding="utf-8").splitlines() if line.strip()]
    names = [line.split("==", 1)[0].lower() for line in lines]
    counts = Counter(names)
    duplicates = {name for name, count in counts.items() if count > 1}
    by_name: dict[str, list[str]] = defaultdict(list)
    for line, name in zip(lines, names):
        by_name[name].append(line)

    groups: list[tuple[str, list[str]]] = []
    ordinary = [line for line, name in zip(lines, names) if name not in duplicates]
    if ordinary:
        groups.append(("ordinary", ordinary))
    for name in sorted(duplicates):
        for line in by_name[name]:
            version = line.split("==", 1)[1]
            label = re.sub(r"[^A-Za-z0-9_.-]+", "-", f"{name}-{version}")
            groups.append((label, [line]))

    work.mkdir(parents=True, exist_ok=True)
    for label, requirements in groups:
        req = work / f"{label}.txt"
        req.write_text("".join(line + "\n" for line in requirements), encoding="utf-8")
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip_audit",
                "--strict",
                "--progress-spinner",
                "off",
                "--no-deps",
                "--disable-pip",
                "-r",
                str(req),
            ],
            check=True,
        )


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(f"usage: {argv[0]} PINS_FILE WORK_DIR", file=sys.stderr)
        return 2
    audit(Path(argv[1]), Path(argv[2]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
