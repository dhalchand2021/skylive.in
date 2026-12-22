"""Exercise the installer offline with a fake SDK and no real package installs."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "posix", reason="macOS installer uses sh")
ROOT = Path(__file__).resolve().parents[1]
MISSING = ("external macro implementation type 'SwiftUIMacros.StateMacro' could not be found "
           "for macro 'State()'; plugin for module 'SwiftUIMacros' not found")


def install(tmp_path: Path, *args: str, diagnostic: str = "") -> subprocess.CompletedProcess[str]:
    root = tmp_path / "freefall checkout"
    (root / "scripts").mkdir(parents=True)
    shutil.copy(ROOT / "scripts/install.sh", root / "scripts")

    def stub(name: str, body: str) -> None:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o755)

    stub("bin/uname", "echo Darwin")
    stub("bin/sw_vers", "echo 27.2.1")
    stub("bin/uv", "echo installing")
    stub(".venv/bin/python", "exit 0")
    stub("bin/swift", "echo 'Apple Swift version 6.4.2'")
    stub("bin/swiftc", """
        echo "$* $DEVELOPER_DIR $SDKROOT" > probe
        cat >> probe
        if [ -n "$DIAGNOSTIC" ]; then echo "$DIAGNOSTIC" >&2; exit 1; fi
    """)
    stub("app/scripts/bundle.sh", 'echo "bundle: ${FREEFALL_CONFIG:-release} $DEVELOPER_DIR $SDKROOT"')
    env = {"PATH": f"{root}/bin:/usr/bin:/bin", "HOME": str(tmp_path), "DIAGNOSTIC": diagnostic,
           "DEVELOPER_DIR": "/custom Developer", "SDKROOT": "/custom SDK"}
    return subprocess.run(["sh", "scripts/install.sh", *args], cwd=root, env=env,
                          text=True, capture_output=True, timeout=60)


def test_missing_swiftui_plugin_explains_per_build_xcode_selection(tmp_path: Path) -> None:
    result = install(tmp_path, diagnostic=MISSING)
    assert result.returncode == 1
    assert "SwiftUIMacros" in result.stderr
    assert "DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer make app" in result.stderr
    assert "installing" not in result.stdout
    assert not (tmp_path / "Library").exists()


@pytest.mark.parametrize("diagnostic", ["", "error: no such module 'SwiftUI'"])
def test_other_toolchains_reach_the_normal_build(tmp_path: Path, diagnostic: str) -> None:
    result = install(tmp_path, "--debug", diagnostic=diagnostic)
    assert result.returncode == 0, result.stderr
    probe = (tmp_path / "freefall checkout/probe").read_text()
    assert "-typecheck" in probe and "@State" in probe
    assert "/custom Developer /custom SDK" in probe
    assert "bundle: debug /custom Developer /custom SDK" in result.stdout


def test_brain_only_never_probes_swiftui(tmp_path: Path) -> None:
    result = install(tmp_path, "--brain", diagnostic=MISSING)
    assert result.returncode == 0, result.stderr
    assert "installing" in result.stdout
    assert not (tmp_path / "freefall checkout/probe").exists()
