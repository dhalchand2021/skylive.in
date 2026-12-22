#requires -Version 5.1
<#
.SYNOPSIS
Install Freefall from this checkout for the current Windows user.

.DESCRIPTION
Uses py.exe to select a Python 3.11+ runtime, creates a new .venv or reuses a
usable one, installs
this checkout in editable mode with microphone/voice support, and creates a
Start Menu shortcut that runs freefall.windows_app with pythonw.exe. Use
-NoVoice to omit sounddevice from a source installation.

.PARAMETER PythonVersion
The version selector passed to py.exe. Defaults to "3" (latest installed
Python 3). Examples: "3", "3.12".

.PARAMETER Dev
Also install the [dev] extra so scripts/test.ps1 can run pytest.

.PARAMETER Voice
Retained for compatibility: voice is included by default. Use -NoVoice to omit it.

.PARAMETER NoVoice
Omit microphone/playback support from a source installation. Portable builds always include it.

.PARAMETER NoShortcut
Skip creating the Start Menu shortcut.
#>
[CmdletBinding()]
param(
    [ValidatePattern('^\d+(\.\d+)?$')]
    [string]$PythonVersion = '3',

    [switch]$Dev,

    [switch]$Voice,

    [switch]$NoVoice,

    [switch]$NoShortcut
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-NativeSuccess {
    param([string]$Action)

    if ($LASTEXITCODE -ne 0) {
        throw "$Action failed with exit code $LASTEXITCODE."
    }
}

$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$venvDir = Join-Path $repoRoot '.venv'
$venvPython = Join-Path $venvDir 'Scripts\python.exe'
$venvPythonw = Join-Path $venvDir 'Scripts\pythonw.exe'

Write-Host '==> Selecting Python with py.exe'
$pyCommand = Get-Command py.exe -ErrorAction SilentlyContinue
if ($null -eq $pyCommand) {
    throw 'Python Launcher (py.exe) was not found. Install Python 3.11 or newer from https://www.python.org/downloads/windows/ with the Python Launcher enabled.'
}

$selector = "-$PythonVersion"
$probeLines = @(& $pyCommand.Source $selector -c "import sys; print(sys.executable); print('%d.%d.%d' % sys.version_info[:3])")
Assert-NativeSuccess "py.exe selector '$selector'"
if ($probeLines.Count -lt 2) {
    throw "py.exe selector '$selector' did not report a Python executable and version."
}

$selectedPython = ([string]$probeLines[0]).Trim()
$selectedVersionText = ([string]$probeLines[1]).Trim()
try {
    $selectedVersion = [version]$selectedVersionText
} catch {
    throw "Could not parse the Python version reported by py.exe: '$selectedVersionText'."
}
if ($selectedVersion -lt [version]'3.11') {
    throw "Freefall requires Python 3.11 or newer, but py.exe selector '$selector' selected Python $selectedVersionText ($selectedPython)."
}
Write-Host "    Python $selectedVersionText at $selectedPython"

Write-Host '==> Preparing .venv'
$venvUsable = $false
if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
    $existingLines = @(& $venvPython -c "import sys; print('%d.%d.%d' % sys.version_info[:3])")
    if ($LASTEXITCODE -eq 0 -and $existingLines.Count -ge 1) {
        $existingVersionText = ([string]$existingLines[0]).Trim()
        try {
            if ([version]$existingVersionText -ge [version]'3.11') {
                $venvUsable = $true
            }
        } catch {
            $venvUsable = $false
        }
    }
}

if (-not $venvUsable) {
    $expectedVenv = [System.IO.Path]::GetFullPath((Join-Path $repoRoot '.venv'))
    $actualVenv = [System.IO.Path]::GetFullPath($venvDir)
    if (-not [string]::Equals($expectedVenv, $actualVenv, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to replace an unexpected virtual environment path: $actualVenv"
    }
    if (Test-Path -LiteralPath $venvDir) {
        Write-Host '    Existing .venv is unusable; it will be left unchanged.'
        throw 'The existing .venv is not usable. Keep or rename it, then run the installer again.'
    }

    & $pyCommand.Source $selector -m venv $venvDir
    Assert-NativeSuccess 'Creating .venv with py.exe'
}

if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    throw "The virtual environment does not contain $venvPython."
}
if (-not (Test-Path -LiteralPath $venvPythonw -PathType Leaf)) {
    throw "The virtual environment does not contain $venvPythonw."
}

$venvVersionLines = @(& $venvPython -c "import sys; print('%d.%d.%d' % sys.version_info[:3])")
Assert-NativeSuccess 'Checking the virtual environment Python version'
$venvVersionText = ([string]$venvVersionLines[0]).Trim()
if ([version]$venvVersionText -lt [version]'3.11') {
    throw "The .venv interpreter is Python $venvVersionText; Freefall requires 3.11 or newer."
}
Write-Host "    Using Python $venvVersionText in $venvDir"

Write-Host '==> Installing Freefall in editable mode'
$extras = @()
if ($Dev) { $extras += 'dev' }
if ($Voice -and $NoVoice) { throw 'Choose either -Voice or -NoVoice.' }
if (-not $NoVoice) { $extras += 'voice' }
$installTarget = if ($extras.Count) { '.[' + ($extras -join ',') + ']' } else { '.' }
Push-Location -LiteralPath $repoRoot
try {
    & $venvPython -m pip install --disable-pip-version-check -e $installTarget
    Assert-NativeSuccess 'pip install'
} finally {
    Pop-Location
}

& $venvPython -m freefall.cli --version
Assert-NativeSuccess 'Importing freefall.cli'
Write-Host '    Freefall Python package installed.'

$entryStatusLines = @(& $venvPython -c "import importlib.util; print(1 if importlib.util.find_spec('freefall.windows_app') is not None else 0)")
Assert-NativeSuccess 'Checking the freefall.windows_app entry point'
$hasWindowsApp = ($entryStatusLines.Count -ge 1 -and ([string]$entryStatusLines[0]).Trim() -eq '1')
if (-not $hasWindowsApp) {
    throw 'The installed package does not contain the Windows desktop entry point.'
}
& $venvPython -c 'import tkinter; import uiautomation; import comtypes.client; import freefall.windows_worker; import freefall.windows_shell; import freefall.windows_credentials'
if (-not $NoVoice) {
    Assert-NativeSuccess 'Checking desktop/UIA/COM dependencies'
    & $venvPython -c 'import sounddevice as sd; print(sd.get_portaudio_version())'
}
Assert-NativeSuccess 'Checking desktop dependencies'

if (-not $NoShortcut) {
    Write-Host '==> Creating the current user Start Menu shortcut'
    $programsDir = [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)
    if ([string]::IsNullOrWhiteSpace($programsDir)) {
        throw "Windows could not resolve the current user's Start Menu Programs folder."
    }
    if (-not (Test-Path -LiteralPath $programsDir -PathType Container)) {
        New-Item -ItemType Directory -Path $programsDir -Force | Out-Null
    }

    $shortcutPath = Join-Path $programsDir 'Freefall.lnk'
    $wshShell = New-Object -ComObject WScript.Shell
    $shortcut = $wshShell.CreateShortcut($shortcutPath)
    $shortcut.TargetPath = $venvPythonw
    $shortcut.Arguments = '-m freefall.windows_app'
    $shortcut.WorkingDirectory = $repoRoot
    $shortcut.Description = 'Launch Freefall for Windows'

    $iconPath = Join-Path $repoRoot 'windows\Freefall.ico'
    if (Test-Path -LiteralPath $iconPath -PathType Leaf) {
        $shortcut.IconLocation = "$iconPath,0"
    }

    $shortcut.Save()
    Write-Host "    Created $shortcutPath"
    Write-Host '    Target: .venv\Scripts\pythonw.exe -m freefall.windows_app'
}

Write-Host ''
Write-Host 'Freefall installation completed.'
if (-not $NoShortcut) {
    Write-Host 'Launch it from the Start Menu shortcut "Freefall".'
}
Write-Host "CLI:   $venvPython -m freefall.cli --help"
Write-Host 'Tests: .\scripts\test.ps1 (install with -Dev first to add pytest)'
