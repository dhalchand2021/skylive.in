#requires -Version 5.1
[CmdletBinding()]
param([switch]$SkipTests)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $repoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Run scripts/install.ps1 -Dev first.'
}

Push-Location -LiteralPath $repoRoot
try {
    if (-not $SkipTests) {
        & $python -m pytest -p no:cacheprovider
        if ($LASTEXITCODE -ne 0) { throw 'Tests failed; the package was not built.' }
    }
    & $python -m pip install --disable-pip-version-check 'pyinstaller==6.19.0'
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the pinned build tool.' }
    & $python -m PyInstaller --noconfirm --clean windows/Freefall.spec
    if ($LASTEXITCODE -ne 0) { throw 'Windows executable build failed.' }
    $bundle = Join-Path $repoRoot 'dist\Freefall'
    Copy-Item -LiteralPath (Join-Path $repoRoot 'windows\Install.ps1') -Destination $bundle
    Copy-Item -LiteralPath (Join-Path $repoRoot 'windows\Uninstall.ps1') -Destination $bundle
    Copy-Item -LiteralPath (Join-Path $repoRoot 'docs\Windows.md') -Destination $bundle
    Copy-Item -LiteralPath (Join-Path $repoRoot 'LICENSE') -Destination $bundle
    $archive = Join-Path $repoRoot 'dist\Freefall-Windows-x64.zip'
    Compress-Archive -LiteralPath $bundle -DestinationPath $archive -Force
    Write-Host "Built $bundle\Freefall.exe"
    Write-Host "Portable package: $archive"
} finally {
    Pop-Location
}
