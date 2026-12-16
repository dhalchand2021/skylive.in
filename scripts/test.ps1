#requires -Version 5.1
<#
.SYNOPSIS
Run Freefall's Python test suite and doctor check on Windows.

.DESCRIPTION
Runs pytest and then `freefall.cli doctor` from the checkout's .venv.
Run scripts/install.ps1 with -Dev first to install pytest.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'

if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    throw "No .venv interpreter found at $venvPython. Run .\scripts\install.ps1 -Dev first."
}

$pytestStatusLines = @(& $venvPython -c "import importlib.util; print(1 if importlib.util.find_spec('pytest') is not None else 0)")
if ($LASTEXITCODE -ne 0 -or $pytestStatusLines.Count -lt 1 -or ([string]$pytestStatusLines[0]).Trim() -ne '1') {
    throw 'pytest is not installed in .venv. Run .\scripts\install.ps1 -Dev first.'
}

$testExit = 0
$doctorExit = 0

Push-Location -LiteralPath $repoRoot
try {
    Write-Host '==> Running pytest'
    & $venvPython -m pytest
    $testExit = $LASTEXITCODE

    Write-Host ''
    Write-Host '==> Running freefall doctor'
    & $venvPython -m freefall.cli doctor
    $doctorExit = $LASTEXITCODE
} finally {
    Pop-Location
}

if ($testExit -ne 0) {
    exit $testExit
}
if ($doctorExit -ne 0) {
    exit $doctorExit
}

Write-Host ''
Write-Host 'pytest and freefall doctor completed successfully.'
