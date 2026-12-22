"""The Makefile's Rust toolchain resolution.

`$(CARGO)` puts the pinned toolchain's own folder first on PATH, so cargo,
rustc, clippy and rustfmt all come from it. When rustup or the pinned toolchain
is missing there is no folder to add, and an empty entry on PATH is the current
folder: a file named `cargo` in a checkout would run. So a missing toolchain
stops with the install line instead.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MAKE = shutil.which("make")

# The fixtures are `#!/bin/sh` scripts and the last case runs the recipe line
# through /bin/sh, so they need a POSIX shell as well as make: a Windows machine
# with make installed on its own has neither the shebang nor /bin/sh.
pytestmark = [
    pytest.mark.skipif(MAKE is None, reason="needs make"),
    pytest.mark.skipif(sys.platform == "win32", reason="the fixtures are POSIX shell scripts"),
]


def tree(tmp_path: Path, tools: dict[str, str]) -> Path:
    """The repo's Makefile on its own, plus one stand-in program per entry in `tools`."""
    (tmp_path / "Makefile").write_text((ROOT / "Makefile").read_text())
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in tools.items():
        exe = bin_dir / name
        exe.write_text(body)
        exe.chmod(0o755)
    return bin_dir


def plan(tmp_path: Path, bin_dir: Path) -> subprocess.CompletedProcess:
    """`make -n ci-style`: the recipe expanded, nothing run, only `bin_dir` on PATH."""
    env = {"PATH": str(bin_dir), "HOME": str(tmp_path)}
    return subprocess.run([MAKE, "-n", "ci-style"], cwd=tmp_path, env=env, capture_output=True, text=True)


def test_a_missing_toolchain_stops_with_the_install_line(tmp_path):
    bin_dir = tree(tmp_path, {"cargo": "#!/bin/sh\necho hijacked\n"})
    result = plan(tmp_path, bin_dir)
    assert result.returncode != 0
    assert "rustup toolchain install" in result.stderr
    # No recipe at all: nothing that would resolve cargo from the checkout is left to run.
    assert "cargo fmt" not in result.stdout


def test_the_pinned_toolchain_goes_first_on_path(tmp_path):
    bin_dir = tree(tmp_path, {"rustup": "#!/bin/sh\necho /opt/pinned/bin/cargo\n"})
    result = plan(tmp_path, bin_dir)
    assert result.returncode == 0, result.stderr
    assert "PATH=\"$(t='/opt/pinned/bin/cargo'; printf '%s' \"${t%cargo}\"):$PATH\" cargo fmt" in result.stdout


def test_a_toolchain_path_with_a_space_keeps_every_word(tmp_path):
    """make's dir() splits on whitespace, so it dropped the first word of the path."""
    spaced = tmp_path / "My Tools" / "toolchains" / "1.98.1" / "bin"
    spaced.mkdir(parents=True)
    cargo = spaced / "cargo"
    cargo.write_text('#!/bin/sh\necho "cargo ran as $0"\n')
    cargo.chmod(0o755)

    bin_dir = tree(tmp_path, {"rustup": f"#!/bin/sh\necho '{spaced}/cargo'\n"})
    result = plan(tmp_path, bin_dir)
    assert result.returncode == 0, result.stderr
    line = next(line for line in result.stdout.splitlines() if "cargo fmt" in line)

    # Run the recipe line the way make would, with only the stand-in bin folder on PATH.
    ran = subprocess.run(
        ["/bin/sh", "-c", line],
        cwd=tmp_path,
        env={"PATH": str(bin_dir), "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert ran.returncode == 0, ran.stderr
    # The folder ends with a separator, so the shell resolves the executable with two.
    assert f"cargo ran as {spaced}/" in ran.stdout
