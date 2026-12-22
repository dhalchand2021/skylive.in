#requires -Version 7.2
<#
.SYNOPSIS
  Stage the desktop app in dist/Freefall-Windows and create a ZIP.
.DESCRIPTION
  The app must already be built. To stage the Python files in parallel, use
  -BrainOnly, then run with -ReuseBrain once the release binary is ready.
  Python 3.11+ and uv are build tools only. CPython, the wheel lock and the
  signer checks follow clients/windows/packaging/build-msi.ps1. WebView2
  Runtime must be installed on the user's Windows system.
.EXAMPLE
  pwsh scripts/build-windows-portable.ps1 -BrainOnly
  pwsh scripts/build-windows-portable.ps1 -ReuseBrain
#>
[CmdletBinding()]
param(
    [switch] $BrainOnly,
    [switch] $ReuseBrain,
    [string] $AppPath,
    [string] $HostPython = "python"
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$cache = Join-Path $root '.scratch\portable-cache'
$stage = Join-Path $root 'dist\Freefall-Windows'
$runtime = Join-Path $stage 'brain\python'
$python = Join-Path $runtime 'python.exe'
$site = Join-Path $runtime 'Lib\site-packages'
$package = Join-Path $site 'freefall'
$lock = Join-Path $PSScriptRoot 'brain-lock-windows.txt'
$archive = Join-Path $root 'dist\Freefall-Windows.zip'
$version = '3.13.17'
$runtimeSha = '9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38'
$lockSha = (Get-FileHash -LiteralPath $lock).Hash
$receipt = Join-Path $cache "runtime-$version-$lockSha.json"
if (!$AppPath) { $AppPath = Join-Path $root 'clients\target\release\freefall-app.exe' }

function Get-VerifiedResource([string] $File, [string] $Url, [string] $Sha256) {
    $path = Join-Path $cache $File
    if (!(Test-Path -LiteralPath $path)) {
        $part = "$path.$([guid]::NewGuid().ToString('N')).part"
        Invoke-WebRequest -Uri $Url -OutFile $part
        if ((Get-FileHash -LiteralPath $part).Hash -ne $Sha256) { throw "Bad SHA-256 for $Url" }
        Move-Item -LiteralPath $part -Destination $path
    }
    if ((Get-FileHash -LiteralPath $path).Hash -ne $Sha256) { throw "Bad cached file $path" }
    return $path
}

function Assert-PythonSignatures {
    $psf = @(
        'BC3C0F36FC89EE2CAB2F6A91C724C8C0DB625032',
        'D168B1A7474EF0190D23B7CABEB4482986ED73F6',
        '36168EE17C1A240517388540C903BB6717DD2563'
    )
    # Get-AuthenticodeSignature can return a Windows system catalog signature
    # instead of the embedded signature for the exact same Microsoft runtime DLL.
    $microsoft = @{
        '2650247AC56048BC7928663C02733D25898A1D6E' = 'Microsoft Windows Software Compatibility Publisher'
        'AD714D3C4B2B794A95441375C954130E9109EF4C' = 'Microsoft Windows'
        '667BBA1E1F478221AA65DE4F75187A751B03A453' = 'Microsoft Windows'
    }
    $files = @(Get-ChildItem -LiteralPath $runtime -File | Where-Object Extension -In '.exe', '.pyd', '.dll')
    if ($files.Count -ne 30) { throw 'Unexpected layout of CPython 3.13.17' }
    foreach ($file in $files) {
        $sig = Get-AuthenticodeSignature -LiteralPath $file.FullName
        if ($sig.Status -ne 'Valid') { throw "Invalid signature on $($file.Name)" }
        $thumb = $sig.SignerCertificate.Thumbprint
        $name = $sig.SignerCertificate.GetNameInfo('SimpleName', $false)
        $valid = if ($file.Name -in 'vcruntime140.dll','vcruntime140_1.dll') {
            $microsoft.ContainsKey($thumb) -and $microsoft[$thumb] -ceq $name
        } else {
            $thumb -in $psf -and $name -ceq 'Python Software Foundation'
        }
        if (!$valid) { throw "Unknown signer on $($file.Name) ($name, $thumb)" }
    }
}

# Build under a controlled directory. Never remove an existing installation or
# accidentally include untracked files from a previous run in the archive.
foreach ($path in '.scratch', $cache, 'dist', $stage, (Join-Path $stage 'brain'), $runtime, $archive) {
    $full = [IO.Path]::GetFullPath($path, $root)
    if ((Test-Path -LiteralPath $full) -and ((Get-Item -LiteralPath $full -Force).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Cannot use a symlink or junction as build output: $full"
    }
}
New-Item -Path $cache -ItemType Directory -Force | Out-Null
& $HostPython -I -B (Join-Path $PSScriptRoot 'dmg_brain.py') check-lock --target windows
if ($LASTEXITCODE) { throw "Python dependencies do not match the Windows lock file" }
if (!$ReuseBrain) {
    if (Test-Path -LiteralPath $runtime) {
        throw "A runtime is already staged. Use -ReuseBrain or relocate the previous dist\Freefall-Windows directory."
    }
    $zip = "python-$version-embed-amd64.zip"
    $embed = Get-VerifiedResource $zip "https://www.python.org/ftp/python/$version/$zip" $runtimeSha
    $work = Join-Path $root ".scratch\portable-$([guid]::NewGuid().ToString('N'))"
    # uv chooses wheels for the embedded interpreter even when the host is 3.11.
    # No system install, build hooks, Python auto-downloads or unpinned wheels.
    $uv = [Diagnostics.ProcessStartInfo]::new((Get-Command uv -CommandType Application).Source)
    $uv.UseShellExecute = $false
    $uv.WorkingDirectory = $root
    foreach ($key in @($uv.Environment.Keys)) {
        if ($key -match '^(UV_|PIP_|PYTHON)') { [void] $uv.Environment.Remove($key) }
    }
    foreach ($arg in @('--no-config','--no-python-downloads','--cache-dir',(Join-Path $cache 'uv'),
                       'pip','install','--target',$work,'--python-version',$version,
                       '--python-platform','x86_64-pc-windows-msvc','--default-index','https://pypi.org/simple',
                       '--no-deps','--only-binary',':all:','--require-hashes','-r',$lock,'--link-mode','copy')) {
        $uv.ArgumentList.Add($arg)
    }
    $task = [Diagnostics.Process]::Start($uv)
    $task.WaitForExit()
    if ($task.ExitCode) { throw 'Could not stage locked Windows wheels' }
    [IO.Compression.ZipFile]::ExtractToDirectory($embed, $runtime)
    Assert-PythonSignatures
    Set-Content -LiteralPath (Join-Path $runtime 'python313._pth') -Encoding ascii -Value @(
        'python313.zip', '.', 'Lib\site-packages', 'import site'
    )
    # Retain licenses and importable modules. No installer-generated executables,
    # setuptools hooks, executable paths, caches or unused pywin32 desktop tools.
    $prepare = @'
import pathlib, shutil, sys
source, target = map(pathlib.Path, sys.argv[1:])
def omit(folder, names):
    rel = pathlib.Path(folder).relative_to(source).as_posix()
    skip = {"__pycache__", "direct_url.json"}
    if rel == ".":
        skip.update({".lock", "bin", "Scripts", "setuptools", "_distutils_hack", "distutils-precedence.pth",
                     "adodbapi", "isapi", "pythonwin", "win32com", "win32comext", "pythoncom.py", "PyWin32.chm"})
        skip.update(name for name in names if name.startswith("setuptools-") and name.endswith(".dist-info"))
    if rel == "win32":
        skip.update(set(names) - {"lib", "win32api.pyd", "win32job.pyd", "_win32sysloader.pyd", "License.txt"})
    if rel == "pywin32_system32":
        skip.update(name for name in names if name.lower().startswith("pythoncom"))
    return skip
shutil.copytree(source, target, ignore=omit)
'@
    & $HostPython -I -B -c $prepare $work $site
    if ($LASTEXITCODE) { throw "Wheel staging failed" }
} else {
    if (!(Test-Path -LiteralPath $receipt)) { throw "No matching verified runtime for this lock file" }
    Assert-PythonSignatures
}

# Reuse only the untouched third-party runtime. Keep Freefall source fresh, and
# reject stale source, unknown files, links and previously generated bytecode.
$refresh = @'
import hashlib, json, pathlib, shutil, sys
stage, source, receipt = map(pathlib.Path, sys.argv[1:4])
runtime = stage / "brain" / "python"
package = runtime / "Lib" / "site-packages" / "freefall"
paths = list(stage.rglob("*"))
if any(p.is_symlink() or getattr(p, "is_junction", lambda:False)() for p in paths):
    raise SystemExit("Unexpected link in portable output")
manifest = {p.relative_to(runtime).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths if runtime in p.parents and p.is_file() and package not in p.parents}
if sys.argv[4] == "True":
    if manifest != json.loads(receipt.read_text("utf-8")):
        raise SystemExit("The embedded runtime or wheels have changed since staging")
else:
    receipt.write_text(json.dumps(manifest, sort_keys=True), "utf-8")
files = [p for p in source.rglob("*.py") if "__pycache__" not in p.parts]
files.extend([source / "tested_models.json", source / "update_keys.json"])
allowed = {package / p.relative_to(source) for p in files}
for dest in paths:
    if package in dest.parents and dest.is_file() and dest not in allowed:
        raise SystemExit(f"Unexpected staged Python source: {dest}")
for p in files:
    if p.is_symlink() or not p.resolve().is_relative_to(source):
        raise SystemExit(f"Invalid source path: {p}")
    dst = package / p.relative_to(source)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(p, dst)
'@
& $HostPython -I -B -c $refresh $stage (Join-Path $root 'src\freefall') $receipt $ReuseBrain.IsPresent
if ($LASTEXITCODE) { throw 'Runtime verification or source refresh failed' }
$check = @'
import importlib.metadata as md, pathlib, re, sys
import freefall.desktop, freefall.server, mcp.os.win32.utilities, pywintypes, win32api, win32con, win32job
import cryptography, pydantic_core, websockets, PIL.Image, mss
directory = pathlib.Path(sys.executable).parent
assert sys.flags.isolated and sys.flags.dont_write_bytecode
assert all(pathlib.Path(p).is_relative_to(directory) for p in sys.path)
def canonical(n): return re.sub("[-_.]+", "-", n).lower()
pins = {canonical(n):v for n,v in re.findall(r"^([\w.-]+)==([\w.-]+)", pathlib.Path(sys.argv[1]).read_text(), re.M)}
del pins["setuptools"]
assert pins == {canonical(d.name):d.version for d in md.distributions()}
assert freefall.desktop.desktop_config("fake:demo").provider == "fake:demo"
print(f"Verified Python {sys.version.split()[0]} and {len(pins)} isolated runtime dependencies")
'@
& $python -I -B -c $check $lock
if ($LASTEXITCODE) { throw 'Embedded runtime failed its isolated smoke tests' }
if ($BrainOnly) {
    Write-Host "Staged $runtime. Finish with -ReuseBrain after building freefall-app.exe."
    return
}

if (!(Test-Path -LiteralPath $AppPath -PathType Leaf)) { throw "Build $AppPath first" }
$bin = Join-Path $stage 'bin'
$notices = Join-Path $stage 'licenses'
New-Item -ItemType Directory -Force -Path $bin, $notices | Out-Null
Copy-Item -LiteralPath $AppPath -Destination (Join-Path $bin 'freefall-app.exe') -Force
Copy-Item -LiteralPath (Join-Path $root 'LICENSE') -Destination (Join-Path $stage 'LICENSE.txt') -Force
Copy-Item -LiteralPath (Join-Path $root 'clients\windows\panel\sl\LICENSE') -Destination (Join-Path $notices 'SL-UI.txt') -Force
Copy-Item -LiteralPath (Join-Path $root 'clients\windows\panel\sl\copy\OFL.txt') -Destination (Join-Path $notices 'Instrument-Sans.txt') -Force

# The GNU build loads Microsoft's signed DLL next to the executable. Verify
# both the cargo copy and its equality to Microsoft's original SDK package.
$meta = cargo metadata --format-version 1 --manifest-path (Join-Path $root 'clients\Cargo.toml') --locked --offline --filter-platform x86_64-pc-windows-gnu | ConvertFrom-Json
if ($LASTEXITCODE) { throw 'Cannot read the Rust dependency licenses' }
$bindings = @($meta.packages | Where-Object { $_.name -eq 'webview2-com-sys' -and $_.version -eq '0.39.1' })
if ($bindings.Count -ne 1) { throw 'Verify WebView2 loader and notices after upgrading webview2-com-sys' }
$dll = Join-Path (Split-Path -LiteralPath $bindings[0].manifest_path) 'x64\WebView2Loader.dll'
$sdkUrl = 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.3800.47/microsoft.web.webview2.1.0.3800.47.nupkg'
$sdk = Get-VerifiedResource 'webview2.zip' $sdkUrl '56C9F26BDD07916A2D1949FB58A5C7E434DFA1173577DCA879206050C4E718DB'
$reader = [IO.Compression.ZipFile]::OpenRead($sdk)
try {
    $stream = $reader.GetEntry('build/native/x64/WebView2Loader.dll').Open()
    try { $expectedLoader = (Get-FileHash -InputStream $stream).Hash } finally { $stream.Dispose() }
    if ((Get-FileHash -LiteralPath $dll).Hash -ne $expectedLoader -or
        (Get-AuthenticodeSignature -LiteralPath $dll).Status -ne 'Valid') {
        throw 'WebView2Loader.dll failed signature or SHA-256 verification'
    }
    Copy-Item -LiteralPath $dll -Destination $bin -Force
    foreach ($name in 'LICENSE.txt','NOTICE.txt') {
        [IO.Compression.ZipFileExtensions]::ExtractToFile($reader.GetEntry($name), (Join-Path $notices "WebView2-$name"), $true)
    }
} finally { $reader.Dispose() }
$bindingLicense = Get-VerifiedResource 'webview2-rs-LICENSE.txt' 'https://raw.githubusercontent.com/wravery/webview2-rs/edc2caf886175ccaebe86078c9cfe1ae2a187328/LICENSE' '0DCF41516E608BBCB6CDC5229FEB7B86FE4A643B85E7DF251133C93408FDAC73'
Copy-Item -LiteralPath $bindingLicense -Destination $notices -Force
$licenses = foreach ($crate in ($meta.packages | Where-Object source | Sort-Object name, version)) {
    "$($crate.name) $($crate.version) ($($crate.license))"
    if ($crate.name -like 'webview2-com*') { 'See webview2-rs-LICENSE.txt'; continue }
    if ($crate.name -eq 'jpeg-encoder') { 'This software is based in part on the work of the Independent JPEG Group.' }
    $folder = Split-Path -LiteralPath $crate.manifest_path
    $texts = @(Get-ChildItem -LiteralPath $folder -File | Where-Object Name -Match '^license(-mit|-unicode)?$')
    if (!$texts.Count) { throw "Check the license for $($crate.name)" }
    foreach ($file in $texts) { [IO.File]::ReadAllText($file.FullName) }
}
Set-Content -LiteralPath (Join-Path $notices 'Rust.txt') -Value $licenses -Encoding utf8
@'
Freefall for Windows x64

Extract this entire folder and run bin\freefall-app.exe.
Keep the bin and brain folders together. The Microsoft Edge WebView2
Runtime is required. The Python interpreter and packages are included.
This build is unsigned. Keep Windows security protections enabled.

The offline demo runs one sample task without capturing your desktop.
For a real task, select a provider and model in Settings. Start with Dry run.
To limit sharing, open an empty Notepad window and enter notepad.exe in
the application field. Drive can move the pointer, click, scroll and type.
You must approve each task. Closing the window hides Freefall in the tray.

Non-demo tasks can share frames and text with the selected model, even in
Dry run. Voice requests also send audio. Double Esc stops a task in normal
windows. Use the tray menu to quit.

Source projects
https://github.com/Mnilax/freefall
https://github.com/walidboulanouar/freefall

CPython terms are in brain\python\LICENSE.txt. Package licenses and
notices are included with the packages under brain\python\Lib\site-packages.
The licenses folder includes the Rust, WebView2, SL UI and font notices.
'@ | Set-Content -LiteralPath (Join-Path $stage 'README.txt') -Encoding utf8

# Ship only the files this script stages, regardless of other user data in dist.
# Build and test a temporary archive before replacing the old output ZIP.
$pack = @'
import pathlib, sys, zipfile
base, out, temporary = map(pathlib.Path, sys.argv[1:])
fixed = [
    "README.txt", "LICENSE.txt", "bin/freefall-app.exe", "bin/WebView2Loader.dll",
    "licenses/Instrument-Sans.txt", "licenses/SL-UI.txt", "licenses/WebView2-LICENSE.txt",
    "licenses/WebView2-NOTICE.txt", "licenses/webview2-rs-LICENSE.txt", "licenses/Rust.txt"
]
files = [base / s for s in fixed] + sorted(p for p in (base / "brain/python").rglob("*") if p.is_file())
if any(p.is_symlink() or not p.resolve().is_relative_to(base) for p in files):
    raise SystemExit("Cannot ship linked files")
names = {p.relative_to(base.parent).as_posix() for p in files}
with zipfile.ZipFile(temporary, "x", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
    for p in files:
        z.write(p, p.relative_to(base.parent))
with zipfile.ZipFile(temporary) as z:
    assert z.testzip() is None and set(z.namelist()) == names
temporary.replace(out)
print(f"Verified {len(files)} archived files ({out.stat().st_size/1048576:.1f} MiB)")
'@
$temporary = Join-Path $root ".scratch\portable-$([guid]::NewGuid().ToString('N')).zip"
& $HostPython -I -B -c $pack $stage $archive $temporary
if ($LASTEXITCODE) { throw "Failed to write or verify portable archive" }
Write-Host "Built $archive"
Write-Host "SHA-256 $((Get-FileHash -LiteralPath $archive).Hash)"
