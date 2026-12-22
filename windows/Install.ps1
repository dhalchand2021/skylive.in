#requires -Version 5.1
# Optional per-user shortcut for an extracted portable bundle. No admin rights.
[CmdletBinding()]
param()
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$executable = Join-Path $PSScriptRoot 'Freefall.exe'
if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) {
    throw 'Extract the complete Freefall folder before running Install.ps1.'
}
$programs = [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)
if ([string]::IsNullOrWhiteSpace($programs)) { throw 'The Start Menu folder is not available.' }
foreach ($required in @('FreefallWorker.exe')) {
    if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot $required) -PathType Leaf)) {
        throw 'Extract the complete Freefall folder, including FreefallWorker.exe and _internal.'
    }
}
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot '_internal') -PathType Container)) {
    throw 'The shared _internal runtime is missing; extract the whole ZIP.'
}
New-Item -ItemType Directory -Path $programs -Force | Out-Null
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $programs 'Freefall.lnk'))
$shortcut.TargetPath = $executable
$shortcut.WorkingDirectory = $PSScriptRoot
$shortcut.Description = 'Freefall for Windows'
$shortcut.IconLocation = "$executable,0"
$shortcut.Save()
Write-Host 'Installed the Freefall Start Menu shortcut for the current user.'
Write-Host 'Keep this extracted folder in place. Run Uninstall.ps1 to remove the shortcut.'
