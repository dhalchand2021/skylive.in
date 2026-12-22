"""Exercise the MSI staging step without a toolchain or downloads."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_check_msi import pe

REPO = Path(__file__).resolve().parents[1]
SCRIPT = Path("clients/windows/packaging/build-msi.ps1")
# build-msi.ps1 runs this on the client it built, so the fake checkout needs it.
CHECK_MSI = Path("scripts/ci/check_msi.py")


@pytest.mark.skipif(sys.platform != "win32" and not shutil.which("pwsh"), reason="needs PowerShell")
@pytest.mark.parametrize("checkout", ["plain", "build[2026]"])
def test_msi_uses_literal_checkout_paths(tmp_path, checkout):
    root = tmp_path / checkout
    script = root / SCRIPT
    script.parent.mkdir(parents=True)
    shutil.copyfile(REPO / SCRIPT, script)
    # The script copies the tray's typeface and its licence next to the exe.
    shutil.copytree((REPO / SCRIPT).parent / "fonts", script.parent / "fonts")
    (root / CHECK_MSI).parent.mkdir(parents=True)
    shutil.copyfile(REPO / CHECK_MSI, root / CHECK_MSI)
    exe = root / "clients/target/release/freefall-windows.exe"
    exe.parent.mkdir(parents=True)
    client = pe(["KERNEL32.dll"])  # a client the import check passes
    exe.write_bytes(client)
    tray_exe = root / "clients/target/release/freefall-tray.exe"
    tray_exe.write_bytes(b"tray fixture")
    # The tray UI is built with npm before the Python download; a stand-in npm
    # answers ci, typecheck and build, and leaves a built page behind.
    ui = root / "clients/windows/ui"
    (ui / "dist").mkdir(parents=True)
    (ui / "package.json").write_text('{"name":"ui"}\n', encoding="utf-8")
    (ui / "dist/index.html").write_text("<html></html>\n", encoding="utf-8")
    fake_npm = tmp_path / "bin/npm.cmd"
    fake_npm.parent.mkdir()
    fake_npm.write_text("@exit /b 0\n", encoding="utf-8")
    stage = script.parent / "out/stage"
    stage.mkdir(parents=True)
    stale = stage / "stale.txt"
    stale.touch()

    command = r"""
    $ErrorActionPreference = 'Stop'
    function cargo {
        $global:LASTEXITCODE = 0
        $exe = Join-Path $env:CHECKOUT 'clients\target\release\freefall-windows.exe'
        @{ reason = 'compiler-artifact'; target = @{ name = 'freefall-windows' }; executable = $exe } |
            ConvertTo-Json -Compress
    }
    function Invoke-WebRequest { throw 'stopped before download' }
    try {
        $script = Join-Path $env:CHECKOUT 'clients\windows\packaging\build-msi.ps1'
        & $script -PythonUrl offline -PythonSha256 ('0' * 64)
    } catch {
        if ($_.Exception.Message -ne 'stopped before download') { throw }
        exit 0
    }
    exit 1
    """
    subprocess.run(
        [shutil.which("pwsh") or "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=tmp_path,
        env={
            **os.environ,
            "CHECKOUT": str(root),
            "PATH": f"{fake_npm.parent}{os.pathsep}{os.environ['PATH']}",
        },
        check=True,
        timeout=60,
    )
    assert not stale.exists()
    assert (stage / "bin" / exe.name).read_bytes() == client
    assert (stage / "bin" / tray_exe.name).read_bytes() == b"tray fixture"
    assert (stage / "bin/fonts/OFL.txt").is_file()
    assert (stage / "bin/ui/index.html").is_file()
