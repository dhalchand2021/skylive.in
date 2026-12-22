#requires -Version 5.1
<#
.SYNOPSIS
Remove the current user's Freefall Start Menu shortcut.

.DESCRIPTION
Deletes the Start Menu shortcut only when it targets this checkout's .venv
pythonw.exe and freefall.windows_app entry point. It never deletes the project
checkout, .venv, configuration, user data, or environment variables. Safe when
the matching shortcut is already absent.
#>
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$programsDir = [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)
if ([string]::IsNullOrWhiteSpace($programsDir)) {
    throw "Windows could not resolve the current user's Start Menu Programs folder."
}

$shortcutPath = Join-Path $programsDir 'Freefall.lnk'
if (Test-Path -LiteralPath $shortcutPath -PathType Leaf) {
    $repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
    $expected = [IO.Path]::GetFullPath((Join-Path $repoRoot '.venv\Scripts\pythonw.exe'))
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($shortcutPath)
    if ([string]::Equals($shortcut.TargetPath, $expected, [StringComparison]::OrdinalIgnoreCase) -and
        $shortcut.Arguments.Trim() -eq '-m freefall.windows_app') {
        Remove-Item -LiteralPath $shortcutPath -Force
        Write-Host "Removed Start Menu shortcut: $shortcutPath"
    } else {
        Write-Host 'The shortcut belongs to another Freefall installation; it was kept.'
    }
} else {
    Write-Host "No Start Menu shortcut found at: $shortcutPath"
}

Write-Host 'Kept the project checkout, .venv, user configuration/data, and environment variables.'
