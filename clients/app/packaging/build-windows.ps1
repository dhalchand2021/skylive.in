<#
.SYNOPSIS
  Build the Freefall Windows bundles (MSI and NSIS) from the Tauri shell, with
  the brain on the python.org embeddable Python. Builds only; never uploads.

.EXAMPLE
  pwsh clients/app/packaging/build-windows.ps1 -HostPython python
#>
param(
  [string] $HostPython = "python",
  [switch] $NoBrain
)
$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
$Here = $PSScriptRoot
$Root = (Resolve-Path -LiteralPath (Join-Path $Here "..\..\..")).Path
$App = Join-Path $Root "clients\app"

Write-Host "1/4 UI"
Push-Location (Join-Path $App "ui")
try {
  npm ci --ignore-scripts
  if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
  npm run build
  if ($LASTEXITCODE -ne 0) { throw "ui build failed" }
} finally { Pop-Location }

$Config = @()
if ($NoBrain) {
  Write-Host "2/4 brain: skipped (-NoBrain)"
  if (Test-Path -LiteralPath (Join-Path $Here "stage")) { Remove-Item -LiteralPath (Join-Path $Here "stage") -Recurse -Force }
} else {
  Write-Host "2/4 brain"
  & (Join-Path $Here "stage-brain-windows.ps1") -HostPython $HostPython
  if ($LASTEXITCODE -ne 0) { throw "staging the brain failed" }
  $Config = @("--config", "tauri.bundle.conf.json")
}

Write-Host "3/4 bundles (msi, nsis)"
# No build-machine paths in the binary, as build-msi.ps1.
$CargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $HOME ".cargo" }
$PreviousRustFlags = $env:RUSTFLAGS
$env:RUSTFLAGS = "--remap-path-prefix=$Root=freefall --remap-path-prefix=$CargoHome=cargo"
$env:CARGO_TARGET_DIR = Join-Path $Here "out\target"
Push-Location (Join-Path $App "shell")
try {
  & (Join-Path $App "ui\node_modules\.bin\tauri.cmd") build @Config --bundles "msi,nsis" -- --locked
  if ($LASTEXITCODE -ne 0) { throw "tauri build failed" }
} finally {
  Pop-Location
  $env:RUSTFLAGS = $PreviousRustFlags
}

Write-Host "4/4 SHA256SUMS"
$Dist = Join-Path $Here "dist"
if (Test-Path -LiteralPath $Dist) { Remove-Item -LiteralPath $Dist -Recurse -Force }
$Files = @(Get-ChildItem -LiteralPath (Join-Path $env:CARGO_TARGET_DIR "release\bundle") -Recurse -File |
  Where-Object { $_.Extension -in @(".msi", ".exe") } | ForEach-Object { $_.FullName })
if ($Files.Count -eq 0) { throw "no bundle was produced" }
python (Join-Path $Here "sums.py") write $Dist @Files
if ($LASTEXITCODE -ne 0) { throw "SHA256SUMS failed" }
Write-Host "built (not published): $Dist"
