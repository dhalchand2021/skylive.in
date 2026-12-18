# Build a portable Freefall for Windows folder (no installer, no signing).
#
# Stages out\Freefall-win-x64\ with:
#   freefall.exe            the desktop app (tray, WebView2 popover, voice, overlay)
#   freefall-windows.exe    the terminal client (preview)
#   WebView2Loader.dll      next to freefall.exe (wry links WebView2 dynamically)
#   freefall.ico            tray and window icon
#   libunwind.dll, libwinpthread-1.dll  only for x86_64-pc-windows-gnullvm builds
#   Run-Freefall.cmd        starts the app from this folder
#   README.txt
#
# The brain is not bundled here: for an installed copy use the MSI
# (clients\windows\packaging\build-msi.ps1); with this folder set
# FREEFALL_PYTHON to a Python that has Freefall installed, or point
# FREEFALL_BRAIN_URL at a running brain.
#
# .EXAMPLE
#   pwsh clients/windows-app/packaging/build-portable.ps1
param(
  [string] $Version = "0.3.0",
  [switch] $SkipBuild
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Here = $PSScriptRoot
$App = (Resolve-Path -LiteralPath (Join-Path $Here "..")).Path
$Root = (Resolve-Path -LiteralPath (Join-Path $App "..\..")).Path
$Out = Join-Path $Here "out"
$Stage = Join-Path $Out "Freefall-win-x64"
$CargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $HOME ".cargo" }

if (-not $SkipBuild) {
  $PreviousRustFlags = $env:RUSTFLAGS
  try {
    $env:RUSTFLAGS = "--remap-path-prefix=$Root=freefall --remap-path-prefix=$CargoHome=cargo"
    cargo build --locked --release --manifest-path (Join-Path $Root "clients\Cargo.toml") -p freefall-app --bin freefall
    if ($LASTEXITCODE -ne 0) { throw "cargo build of the desktop app failed" }
    cargo build --locked --release --manifest-path (Join-Path $Root "clients\Cargo.toml") -p freefall-windows --bin freefall-windows
    if ($LASTEXITCODE -ne 0) { throw "cargo build of the terminal client failed" }
  } finally {
    $env:RUSTFLAGS = $PreviousRustFlags
  }
}

if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path $Stage | Out-Null

$Release = Join-Path $Root "clients\target\release"
foreach ($File in @("freefall.exe", "freefall-windows.exe", "WebView2Loader.dll")) {
  $Source = Join-Path $Release $File
  if (-not (Test-Path -LiteralPath $Source)) { throw "missing $Source (did the build finish?)" }
  Copy-Item -LiteralPath $Source -Destination $Stage
}
Copy-Item -LiteralPath (Join-Path $App "assets\freefall.ico") -Destination $Stage

# gnullvm builds link the unwinder and pthread runtime dynamically from
# llvm-mingw; msvc builds need neither. Copy them when they are on PATH.
foreach ($Dll in @("libunwind.dll", "libwinpthread-1.dll")) {
  foreach ($Dir in ($env:PATH -split ";")) {
    if (-not $Dir) { continue }
    $Candidate = Join-Path $Dir.Trim('"') $Dll
    if (Test-Path -LiteralPath $Candidate) {
      Copy-Item -LiteralPath $Candidate -Destination $Stage
      break
    }
  }
}

$Run = @"
@echo off
rem Freefall for Windows (portable). Needs FREEFALL_PYTHON (a Python with
rem Freefall installed) or an installed brain, unless FREEFALL_BRAIN_URL
rem names a brain that is already running.
start "" "%~dp0freefall.exe" %*
"@
[IO.File]::WriteAllText((Join-Path $Stage "Run-Freefall.cmd"), ($Run -replace "`r?`n", "`r`n"), [Text.Encoding]::ASCII)

$Readme = @"
Freefall $Version for Windows (portable)

Run-Freefall.cmd starts the desktop app. Look for the leaf icon in the system
tray. Closing the window keeps Freefall running; quit it from the tray menu.

The brain is not bundled in this folder:
  - install Freefall with the MSI to get the bundled brain, or
  - set FREEFALL_PYTHON to a python.exe that has Freefall installed
    (for a source checkout: .venv\Scripts\python.exe), or
  - set FREEFALL_BRAIN_URL=ws://127.0.0.1:8765/v1/session to use a brain
    started by hand (freefall-brain.cmd).

Settings: %APPDATA%\Freefall\settings.json. API keys: Windows Credential
Manager. Talk shortcut: hold Ctrl+Alt+Space (configurable in Settings).
"@
[IO.File]::WriteAllText((Join-Path $Stage "README.txt"), ($Readme -replace "`r?`n", "`r`n"), [Text.Encoding]::ASCII)

Write-Host "portable folder: $Stage"
Get-ChildItem -LiteralPath $Stage | ForEach-Object { Write-Host "  $($_.Name)" }
