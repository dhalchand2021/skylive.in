<#
.SYNOPSIS
  Stage the brain for the Freefall Tauri bundle on Windows x64 (MSI and NSIS).

.DESCRIPTION
  The same steps, pins and checks as clients/windows/packaging/build-msi.ps1
  (steps 2 and 3, copied from it unchanged so no check is weakened): the
  python.org embeddable Python (pinned version and SHA-256, every executable
  validly signed by the exact expected signer), then the brain's dependencies
  from the hash lock scripts\brain-lock-windows.txt (--require-hashes --no-deps,
  wheels only, PyPI only), the brain built offline from this checkout, paths
  of this machine stripped, byte-code compiled, imports proven.

  The result is clients\app\packaging\stage\brain\python, which
  tauri.bundle.conf.json bundles as resources (the app finds brain\python\python.exe
  next to its program). Nothing is signed, uploaded or published.

.EXAMPLE
  pwsh clients/app/packaging/stage-brain-windows.ps1 -HostPython python
#>
param(
  # Bump both values together: the SHA-256 is the one python.org lists for
  # python-<version>-embed-amd64.zip.
  [ValidatePattern('^3\.\d+\.\d+$')] [string] $PythonVersion = "3.13.17",
  [ValidatePattern('^[0-9a-fA-F]{64}$')] [string] $PythonSha256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38",
  # A full Python of the same major.minor that runs pip (CI: actions/setup-python).
  [string] $HostPython = "python"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Here = $PSScriptRoot
$Root = (Resolve-Path -LiteralPath (Join-Path $Here "..\..\..")).Path
$Out = Join-Path $Here "out"
$Stage = Join-Path $Here "stage"
function Test-Ascii([string] $Text) { -not @($Text.ToCharArray() | Where-Object { [int] $_ -gt 127 }) }

if (Test-Path -LiteralPath $Stage) { Remove-Item -LiteralPath $Stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Join-Path $Stage "brain"), $Out | Out-Null

Write-Host "1/2 python.org embeddable Python $PythonVersion, checked and signed"
$PythonUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
$Archive = Join-Path $Out "python-embed.zip"
Invoke-WebRequest -Uri $PythonUrl -OutFile $Archive -UseBasicParsing
$Actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $Archive).Hash
if ($Actual -ne $PythonSha256.ToUpperInvariant()) { throw "Python archive SHA-256 is $Actual, expected $PythonSha256" }
$PyDir = Join-Path $Stage "brain\python"
# One spelling for a folder, whatever its slashes or a trailing separator, so
# "is this file in the top folder" does not depend on how the path was built.
function Get-FullDir([string] $Path) {
  [IO.Path]::GetFullPath($Path).Replace('/', '\').TrimEnd('\')
}
$PyDirFull = Get-FullDir $PyDir
Expand-Archive -LiteralPath $Archive -DestinationPath $PyDir
$Python = Join-Path $PyDir "python.exe"
if (-not (Test-Path -LiteralPath $Python)) { throw "the archive has no python.exe (use the embed-amd64 zip)" }
# Every executable file python.org ships must carry a valid signature from an
# exact, expected signer: that is what Smart App Control lets run. The two
# Visual C++ runtime DLLs are Microsoft's; everything else is the Python
# Software Foundation's, under one of the certificates python.org used for
# this release. Signers are matched by certificate thumbprint (SHA-1, as
# Windows reports it) and by exact common name, never by substring. The
# SHA-256 pin on the archive above is what fixes the files themselves.
# A version bump can change the signers: the error names every file that did
# not match, with its signer and thumbprint.
$PsfName = "Python Software Foundation"
$PsfThumbprints = @(
  "BC3C0F36FC89EE2CAB2F6A91C724C8C0DB625032",  # python.exe, the core DLLs and the .pyd files
  "D168B1A7474EF0190D23B7CABEB4482986ED73F6",  # libcrypto-3.dll, libssl-3.dll
  "36168EE17C1A240517388540C903BB6717DD2563"   # libffi-8.dll
)
# Microsoft's signer for the runtime DLLs, as exact (thumbprint, name) pairs.
# The file's own signature is "Microsoft Windows Software Compatibility
# Publisher". Windows ships the same runtime DLLs, and on a Windows runner
# Get-AuthenticodeSignature reported the system catalog's "Microsoft Windows"
# signature for vcruntime140_1.dll instead. Either one is accepted.
$MsSigners = @{
  "2650247AC56048BC7928663C02733D25898A1D6E" = "Microsoft Windows Software Compatibility Publisher"  # embedded
  "AD714D3C4B2B794A95441375C954130E9109EF4C" = "Microsoft Windows"  # Windows system catalog
}
$MsFiles = @("vcruntime140.dll", "vcruntime140_1.dll")
$PeFilter = { $_.Extension -in @(".exe", ".dll", ".pyd") }
$SimpleName = [System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName
$PyBinaries = @(Get-ChildItem -LiteralPath $PyDir -Recurse -File | Where-Object $PeFilter)
if ($PyBinaries.Count -lt 10) { throw "too few binaries in the embeddable Python ($($PyBinaries.Count))" }
$Unexpected = @()
foreach ($f in $PyBinaries) {
  $sig = Get-AuthenticodeSignature -LiteralPath $f.FullName
  $cert = $sig.SignerCertificate
  $cn = if ($cert) { $cert.GetNameInfo($SimpleName, $false) } else { "" }
  $thumb = if ($cert) { $cert.Thumbprint.ToUpperInvariant() } else { "" }
  if ($MsFiles -ccontains $f.Name -and (Get-FullDir $f.DirectoryName) -eq $PyDirFull) {
    $ok = $sig.Status -eq "Valid" -and $MsSigners.ContainsKey($thumb) -and $cn -ceq $MsSigners[$thumb]
  } else {
    $ok = $sig.Status -eq "Valid" -and $cn -ceq $PsfName -and $PsfThumbprints -ccontains $thumb
  }
  if (-not $ok) {
    $Unexpected += "$($f.Name): status $($sig.Status), signer '$cn', thumbprint $thumb"
  }
}
if ($Unexpected.Count -gt 0) {
  # Every file at once, so one run shows all of them.
  foreach ($line in $Unexpected) { Write-Host "unexpected signature: $line" }
  throw "$($Unexpected.Count) file(s) in the embeddable Python have an unexpected signature: $($Unexpected -join '; ')"
}
# The ._pth file is the whole sys.path of an embeddable Python (environment
# variables and the registry are ignored). Add site-packages for the brain and
# its dependencies, and import site so their .pth files are read.
$Pth = @(Get-ChildItem -LiteralPath $PyDir -Filter "python*._pth")
if ($Pth.Count -ne 1) { throw "expected one python*._pth file, found $($Pth.Count)" }
$StdlibZip = $Pth[0].BaseName + ".zip"
Set-Content -LiteralPath $Pth[0].FullName -Encoding ascii -Value @($StdlibZip, ".", "Lib\site-packages", "import site")
$SitePackages = Join-Path $PyDir "Lib\site-packages"
New-Item -ItemType Directory -Force -Path $SitePackages | Out-Null

Write-Host "2/2 brain and its hash-locked dependencies (wheels only)"
$Want = ($PythonVersion -split '\.')[0..1] -join '.'
$HostMinor = (& $HostPython -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
if ($LASTEXITCODE -ne 0) { throw "cannot run the host Python '$HostPython'" }
if ($HostMinor -ne $Want) { throw "the host Python is $HostMinor; it must be $Want, like the embeddable Python" }
# As the macOS DMG build does (scripts/dmg_brain.py): every dependency is an
# exact pin in pyproject.toml, installed from scripts/brain-lock-windows.txt
# with --require-hashes --no-deps from PyPI only, with no pip config file and
# no PIP_* variable from this machine. The lock must match the pins, and pip's
# report must hold exact pins only. The brain itself is then built offline
# with the setuptools the lock installed into a throwaway build venv
# (--no-build-isolation --no-index), so nothing unhashed is downloaded.
$Lock = Join-Path $Root "scripts\brain-lock-windows.txt"
$LockTool = Join-Path $Root "scripts\dmg_brain.py"
Get-ChildItem env: | Where-Object { $_.Name -like "PIP_*" } | ForEach-Object { Remove-Item -LiteralPath "env:$($_.Name)" }
$env:PIP_CONFIG_FILE = "nul"  # os.devnull on Windows: pip reads no config file
$env:PIP_NO_INPUT = "1"
& $HostPython -I $LockTool check-lock --target windows
if ($LASTEXITCODE -ne 0) { throw "scripts\brain-lock-windows.txt does not match pyproject.toml" }
$BuildVenv = Join-Path $Out "build-venv"
if (Test-Path -LiteralPath $BuildVenv) { Remove-Item -LiteralPath $BuildVenv -Recurse -Force }
& $HostPython -I -m venv $BuildVenv
if ($LASTEXITCODE -ne 0) { throw "cannot create the build venv" }
$Pip = Join-Path $BuildVenv "Scripts\python.exe"
$Common = @("-I", "-m", "pip", "install", "--disable-pip-version-check", "--no-cache-dir", "--no-compile",
  "--no-warn-script-location", "--no-deps")
$Locked = @("--require-hashes", "--only-binary", ":all:", "--index-url", "https://pypi.org/simple", "-r", $Lock)
& $Pip @Common @Locked
if ($LASTEXITCODE -ne 0) { throw "pip could not install the locked wheels into the build venv" }
# The venv holds the same locked set: every dependency's own requirements are met.
& $Pip -I -m pip check
if ($LASTEXITCODE -ne 0) { throw "the locked wheels do not satisfy each other's requirements" }
$Report = Join-Path $Out "pip-report.json"
& $Pip @Common @Locked --target $SitePackages --report $Report
if ($LASTEXITCODE -ne 0) { throw "pip could not install the locked wheels" }
& $HostPython -I $LockTool check-report --target windows --report $Report
if ($LASTEXITCODE -ne 0) { throw "pip installed something that is not an exact pin" }
& $Pip @Common --target $SitePackages --no-build-isolation --no-index $Root
if ($LASTEXITCODE -ne 0) { throw "pip install of the brain failed" }
Remove-Item -LiteralPath $BuildVenv -Recurse -Force
# Strip this machine's paths, as the macOS DMG build does:
# - direct_url.json records the checkout this was installed from (file:///...);
# - console-script launchers (site-packages\bin) embed the build-time python.exe path
#   (the brain runs as `python.exe -m freefall.cli`, pip as `python -m pip`);
# - byte-code is compiled once here with the stage folder stripped (-s) and a
#   neutral prefix (-p), and unchecked-hash so it stays valid wherever it lands.
#   -B and -f, as the macOS DMG build does: -I ignores PYTHONDONTWRITEBYTECODE,
#   so the modules compileall and its workers import would be cached with full
#   paths first and then skipped as up to date.
Get-ChildItem -LiteralPath $SitePackages -Recurse -Filter "direct_url.json" | Remove-Item -Force
# Leave out what the brain never runs, as PRUNE_SITE in scripts\dmg_brain.py
# does for the DMG. setuptools only builds the brain above: its unsigned cli
# and gui launchers would ship, and distutils-precedence.pth would run at every
# brain start, even under -I. Of pywin32 the brain uses only what mcp imports
# (mcp\os\win32\utilities.py: pywintypes, win32api, win32con, win32job), so
# Pythonwin, COM, ISAPI, the service host, demos, tests, headers and the other
# extension modules go. The import check below proves what stays still loads.
$Pruned = @()
foreach ($Pattern in @("setuptools", "setuptools-*.dist-info", "_distutils_hack", "distutils-precedence.pth",
    "adodbapi", "isapi", "pythonwin", "win32com", "win32comext", "pythoncom.py",
    "win32\Demos", "win32\test", "win32\scripts", "win32\include", "win32\libs")) {
  foreach ($Item in @(Get-Item -Path (Join-Path $SitePackages $Pattern) -ErrorAction SilentlyContinue)) {
    Remove-Item -LiteralPath $Item.FullName -Recurse -Force
    $Pruned += $Item.Name
  }
}
$Win32Keep = @("win32api.pyd", "win32job.pyd", "_win32sysloader.pyd")
$Win32Dir = Join-Path $SitePackages "win32"
if (-not (Test-Path -LiteralPath (Join-Path $Win32Dir "win32api.pyd"))) { throw "pywin32's win32\win32api.pyd is missing: its layout changed" }
foreach ($Item in @(Get-ChildItem -LiteralPath $Win32Dir -File | Where-Object $PeFilter | Where-Object { $Win32Keep -notcontains $_.Name }) +
    @(Get-ChildItem -LiteralPath (Join-Path $SitePackages "pywin32_system32") -File -Filter "pythoncom*.dll")) {
  Remove-Item -LiteralPath $Item.FullName -Force
  $Pruned += $Item.Name
}
if (-not ($Pruned -contains "setuptools" -and $Pruned -contains "pythonwin")) {
  throw "setuptools or pywin32's pythonwin was not found to leave out: check the prune list ($($Pruned -join ', '))"
}
Write-Host "left out ($($Pruned.Count)): $($Pruned -join ', ')"
# pip --target puts console-script launchers in site-packages\bin.
foreach ($Scripts in @((Join-Path $SitePackages "bin"), (Join-Path $PyDir "Scripts"))) {
  if (Test-Path -LiteralPath $Scripts) { Remove-Item -LiteralPath $Scripts -Recurse -Force }
}
Get-ChildItem -LiteralPath $PyDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
& $Python -I -B -m compileall -f -q -j 0 --invalidation-mode unchecked-hash -s $PyDir -p "brain\python" (Join-Path $PyDir "Lib")
if ($LASTEXITCODE -ne 0) { throw "compileall failed" }
& $Python -I -B -c "import freefall, sys; print('brain', freefall.__name__, sys.version)"
if ($LASTEXITCODE -ne 0) { throw "the bundled brain does not import" }
# What mcp needs of the pruned pywin32 (Job Objects for stdio child processes).
& $Python -I -B -c "import pywintypes, win32api, win32con, win32job, mcp.os.win32.utilities; print('pywin32 ok')"
if ($LASTEXITCODE -ne 0) { throw "pywin32 as pruned does not import" }

# Nothing in what we stage may name the checkout or the stage folder (the same
# rule build-msi.ps1 applies to the MSI): fail if the brain's own files do.
$Needles = @($Root, $Stage) | ForEach-Object { $_; $_.Replace('\', '/') } | Select-Object -Unique
$Own = @(Get-ChildItem -LiteralPath (Join-Path $SitePackages "freefall") -Recurse -File) +
  @(Get-ChildItem -LiteralPath $SitePackages -Directory -Filter "freefall-*.dist-info" | ForEach-Object { Get-ChildItem -LiteralPath $_.FullName -Recurse -File })
foreach ($f in $Own) {
  $bytes = [IO.File]::ReadAllBytes($f.FullName)
  $text = [Text.Encoding]::GetEncoding(28591).GetString($bytes)
  foreach ($n in $Needles) {
    if ($text.Contains($n)) { throw "$($f.FullName) names the build machine path $n" }
  }
}
Write-Host "staged $PyDir (no build machine paths in the brain's own files)"
