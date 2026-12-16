#requires -Version 5.1
<#
.SYNOPSIS
Remove the current user's Freefall Start Menu shortcut.

.DESCRIPTION
Deletes only the Start Menu shortcut created by scripts/install.ps1. It never
deletes the project checkout, .venv, configuration, user data, or environment
variables. Safe to run when the shortcut is already absent.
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
    Remove-Item -LiteralPath $shortcutPath -Force
    Write-Host "Removed Start Menu shortcut: $shortcutPath"
} else {
    Write-Host "No Start Menu shortcut found at: $shortcutPath"
}

Write-Host 'Kept the project checkout, .venv, user configuration/data, and environment variables.'
