#requires -Version 5.1
[CmdletBinding()]
param([switch]$SkipTests)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $repoRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Run scripts/install.ps1 -Dev first (or create the project .venv).'
}
$dist = Join-Path $repoRoot 'dist'
New-Item -ItemType Directory -Path $dist -Force | Out-Null
$steps = New-Object 'System.Collections.Generic.List[object]'
$success = $false
$archive = Join-Path $dist 'Freefall-Windows-x64.zip'
$checksumPath = $archive + '.sha256'
# A failed rebuild must never leave an earlier successful package looking current.
Remove-Item -LiteralPath $archive -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $checksumPath -Force -ErrorAction SilentlyContinue

function Invoke-Python {
    param([string]$Name, [string[]]$Arguments, [string]$Log)
    Write-Host "==> $Name"
    $oldPreference = $ErrorActionPreference
    try {
        # Python/PyInstaller write informational logs to stderr on PowerShell 5.1.
        $ErrorActionPreference = 'Continue'
        & $python @Arguments *> $Log
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $oldPreference
    }
    $steps.Add([ordered]@{ name = $Name; executable = $python; arguments = $Arguments; log = $Log; exit_code = $code })
    if ($code -ne 0) {
        Get-Content -LiteralPath $Log -Tail 50 | Write-Host
        throw "$Name failed with exit code $code. See $Log"
    }
    Write-Host "    exit $code; log $Log"
}

Push-Location -LiteralPath $repoRoot
try {
    Invoke-Python 'Check Windows x64 interpreter' @('-c', 'import sys,struct; assert sys.platform == ''win32'' and struct.calcsize(''P'') == 8, ''Use Windows x64 Python''; print(sys.version); print(sys.executable)') (Join-Path $dist 'Windows-interpreter.log')
    Invoke-Python 'Install pinned build tools and voice/native dependencies' @('-m', 'pip', 'install', '--disable-pip-version-check', '-r', 'windows/build-requirements.txt') (Join-Path $dist 'Windows-dependencies.log')
    Invoke-Python 'Install the checkout with voice support' @('-m', 'pip', 'install', '--disable-pip-version-check', '--no-build-isolation', '-e', '.[voice]') (Join-Path $dist 'Windows-install.log')
    if (-not $SkipTests) {
        Invoke-Python 'Python tests' @('-m', 'pytest', '-p', 'no:cacheprovider') (Join-Path $dist 'Windows-tests.log')
    }
    Invoke-Python 'PyInstaller portable build' @('-m', 'PyInstaller', '--noconfirm', '--clean', 'windows/Freefall.spec') (Join-Path $dist 'Windows-PyInstaller.log')
    $bundle = Join-Path $dist 'Freefall'
    foreach ($relative in @('windows\Install.ps1', 'windows\Uninstall.ps1', 'docs\Windows.md', 'LICENSE')) {
        Copy-Item -LiteralPath (Join-Path $repoRoot $relative) -Destination $bundle
    }
    # This gate always runs, including with -SkipTests. Both native loading and
    # actual hidden GUI startup must pass before a release ZIP can be created.
    Invoke-Python 'Frozen native, hidden GUI and offline protocol smoke' @('scripts/windows-smoke.py', '--bundle', $bundle, '--report', (Join-Path $dist 'Windows-smoke.json')) (Join-Path $dist 'Windows-smoke.log')
    Compress-Archive -LiteralPath $bundle -DestinationPath $archive -Force
    $hash = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    [IO.File]::WriteAllText($checksumPath, "$hash  $([IO.Path]::GetFileName($archive))" + [Environment]::NewLine, (New-Object Text.UTF8Encoding($false)))
    $success = $true
    Write-Host "Built $bundle\Freefall.exe"
    Write-Host "Portable package: $archive"
    Write-Host "SHA256: $hash"
} finally {
    if (-not $success) {
        Remove-Item -LiteralPath $archive -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $checksumPath -Force -ErrorAction SilentlyContinue
    }
    $result = [ordered]@{ ok = $success; tests_skipped = [bool]$SkipTests; archive = $archive; steps = $steps.ToArray() }
    if ($success) { $result['sha256'] = $hash }
    [IO.File]::WriteAllText((Join-Path $dist 'Windows-build.json'), ($result | ConvertTo-Json -Depth 10) + [Environment]::NewLine, (New-Object Text.UTF8Encoding($false)))
    Pop-Location
}
