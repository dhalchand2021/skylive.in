#requires -Version 5.1
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$programs = [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)
if ([string]::IsNullOrWhiteSpace($programs)) { throw 'The Start Menu folder is not available.' }
$path = Join-Path $programs 'Freefall.lnk'
if (Test-Path -LiteralPath $path -PathType Leaf) {
    # Only remove a shortcut that still points to this portable installation.
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($path)
    $expected = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot 'Freefall.exe'))
    if ([string]::Equals($shortcut.TargetPath, $expected, [StringComparison]::OrdinalIgnoreCase)) {
        Remove-Item -LiteralPath $path
    } else {
        Write-Host 'The current shortcut belongs to a different installation; it was kept.'
    }
}
Write-Host 'Shortcut removal complete. User settings, tasks and saved keys were kept.'
