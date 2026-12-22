"""SHA256SUMS for the bundles, the same format sha256sum writes.

    python3 sums.py write OUT_DIR FILE...     copy FILEs into OUT_DIR and write OUT_DIR/SHA256SUMS
    python3 sums.py check OUT_DIR             verify every line of OUT_DIR/SHA256SUMS

Works the same on every runner (Python only). Nothing is uploaded.
"""

import hashlib
import shutil
import sys
from pathlib import Path


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def write(out: Path, files: list[str]) -> int:
    out.mkdir(parents=True, exist_ok=True)
    lines = []
    for f in sorted(files, key=lambda p: Path(p).name):
        src = Path(f)
        if not src.is_file():
            print(f"not a file: {src}", file=sys.stderr)
            return 1
        dst = out / src.name
        if src.resolve() != dst.resolve():
            shutil.copy2(src, dst)
        lines.append(f"{digest(dst)}  {dst.name}")
    (out / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


def check(out: Path) -> int:
    sums = out / "SHA256SUMS"
    bad = 0
    for line in sums.read_text().splitlines():
        want, _, name = line.partition("  ")
        if not name or "/" in name or name.startswith("."):
            print(f"bad line: {line!r}", file=sys.stderr)
            bad += 1
            continue
        ok = (out / name).is_file() and digest(out / name) == want
        print(f"{name}: {'OK' if ok else 'FAILED'}")
        bad += not ok
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[1] == "write":
        return write(Path(argv[2]), argv[3:])
    if len(argv) == 3 and argv[1] == "check":
        return check(Path(argv[2]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
