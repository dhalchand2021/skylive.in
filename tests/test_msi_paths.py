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
    (root / CHECK_MSI).parent.mkdir(parents=True)
    shutil.copyfile(REPO / CHECK_MSI, root / CHECK_MSI)
    exe = root / "clients/target/release/freefall-windows.exe"
    exe.parent.mkdir(parents=True)
    client = pe(["KERNEL32.dll"])  # a client the import check passes
    exe.write_bytes(client)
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
        & $script -HostPython $env:HOST_PYTHON -PythonVersion $env:HOST_VERSION
    } catch {
        if ($_.Exception.Message -ne 'stopped before download') { throw }
        exit 0
    }
    exit 1
    """
    subprocess.run(
        [shutil.which("pwsh") or "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=tmp_path,
        env=dict(os.environ, CHECKOUT=str(root), HOST_PYTHON=sys.executable, HOST_VERSION=sys.version.split()[0]),
        check=True,
        timeout=30,
    )
    assert not stale.exists()
    assert (stage / "bin" / exe.name).read_bytes() == client


@pytest.mark.skipif(sys.platform != "win32" and not shutil.which("pwsh"), reason="needs PowerShell")
def test_wrong_host_python_leaves_the_previous_stage_intact(tmp_path):
    script = tmp_path / SCRIPT
    stage = script.parent / "out/stage"
    stage.mkdir(parents=True)
    shutil.copyfile(REPO / SCRIPT, script)
    previous = stage / "previous.txt"
    previous.write_text("keep", encoding="ascii")

    command = r"""
    $ErrorActionPreference = 'Stop'
    function cargo { throw 'unexpected cargo build' }
    function Invoke-WebRequest { throw 'unexpected download' }
    try {
        & .\clients\windows\packaging\build-msi.ps1 -HostPython $env:HOST_PYTHON -PythonVersion 3.0.0
    } catch {
        if ($_.Exception.Message -notlike 'the host Python is *it must be 3.0,*') { throw }
        exit 0
    }
    exit 1
    """
    subprocess.run(
        [shutil.which("pwsh") or "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=tmp_path,
        env={**os.environ, "HOST_PYTHON": sys.executable},
        check=True,
        timeout=30,
    )
    assert previous.read_text(encoding="ascii") == "keep"
