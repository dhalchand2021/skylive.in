<#
.SYNOPSIS
  Automatically set up an isolated Python 3.13 runtime (~/.freefall/qwen-asr-venv)
  with PyTorch and qwen-asr for Freefall's local Qwen3-ASR speech models.

.DESCRIPTION
  - Zero manual prerequisites:
    1. Reuses an already-installed Python 3.10-3.13 if present (including
       ~/.freefall/python-3.13, py launcher, PATH, or standard install folders).
    2. Auto-detects a pre-downloaded PSF-signed Python 3.13 installer
       (python-3.13.*-amd64.exe / arm64.exe) in ~/.freefall/downloads, ~/.freefall,
       Downloads, Desktop, or -PythonInstaller, verifies its Python Software Foundation
       Authenticode signature, and silently installs it into ~/.freefall/python-3.13.
    3. Otherwise automatically downloads Python 3.13 (China mirrors first by default
       with low-speed auto-failover and live progress bar, falling back to official
       sources and winget). Never modifies system PATH or Freefall's brain runtime.
  - Auto-detects NVIDIA GPU + CUDA driver via nvidia-smi (falls back to CPU).
  - Defaults to China mirrors first (Aliyun / SJTU / Tsinghua TUNA / Huawei / NJU /
    npmmirror) with automatic fallback to official PyTorch / PyPI / python.org; pass
    -MirrorPreference official (or FREEFALL_MIRROR_PREFERENCE=official) for official first.
  - Verifies `import torch, qwen_asr` before writing `.freefall-qwen-asr-ready`.
#>
[CmdletBinding()]
param(
    [string]$VenvDir = "",
    [string]$BasePython = "",
    [string]$PythonInstaller = "",
    [ValidatePattern('^3\.13\.\d+$')]
    [string]$PythonVersion = "3.13.17",
    [ValidateSet("auto", "cuda", "cpu")]
    [string]$Device = "auto",
    [ValidateSet("china", "official")]
    [string]$MirrorPreference = "china",
    [switch]$Force,
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

# Allow environment override when -MirrorPreference was not passed explicitly.
if (-not $PSBoundParameters.ContainsKey("MirrorPreference") -and $env:FREEFALL_MIRROR_PREFERENCE) {
    $envPref = $env:FREEFALL_MIRROR_PREFERENCE.Trim().ToLowerInvariant()
    if ($envPref -eq "china" -or $envPref -eq "official") {
        $MirrorPreference = $envPref
    }
}

# Windows PowerShell 5.1 (.NET Framework 4.x) can default to TLS 1.0/1.1 unless TLS 1.2+ is enabled.
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    if ([Enum]::GetNames([Net.SecurityProtocolType]) -contains "Tls13") {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls13
    }
} catch {}

function Invoke-Native([string]$Exe, [string[]]$ArgList = @()) {
    # PowerShell 5.1 turns native stderr output into terminating errors when
    # ErrorActionPreference=Stop. Always capture exit code explicitly so mirror
    # fallbacks and probes never abort on benign warnings.
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $global:LASTEXITCODE = 0
    try {
        if ($ArgList -and $ArgList.Count -gt 0) {
            & $Exe @ArgList
        } else {
            & $Exe
        }
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Invoke-NativeCapture([string]$Exe, [string[]]$ArgList = @()) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $global:LASTEXITCODE = 0
    try {
        $out = if ($ArgList -and $ArgList.Count -gt 0) {
            & $Exe @ArgList 2>$null
        } else {
            & $Exe 2>$null
        }
        return @{ Code = $LASTEXITCODE; Output = $out }
    } catch {
        return @{ Code = 1; Output = $null }
    } finally {
        $ErrorActionPreference = $prev
    }
}

function Write-Step([string]$Msg) {
    Write-Host ""
    Write-Host "==> $Msg" -ForegroundColor Cyan
}

function Write-Info([string]$Msg) {
    Write-Host "    $Msg"
}

function Write-Warn([string]$Msg) {
    Write-Host "    [WARN] $Msg" -ForegroundColor Yellow
}

function Write-Fail([string]$Msg) {
    Write-Host ""
    Write-Host "[ERROR] $Msg" -ForegroundColor Red
}

function Resolve-FreefallHome {
    if ($env:FREEFALL_MODELS_DIR -and $env:FREEFALL_MODELS_DIR.Trim()) {
        $modelsParent = Split-Path -Parent $env:FREEFALL_MODELS_DIR.Trim()
        if ($modelsParent) {
            return $modelsParent
        }
    }
    $homeDir = $env:USERPROFILE
    if (-not $homeDir) { $homeDir = $HOME }
    return (Join-Path $homeDir ".freefall")
}

function Resolve-DefaultVenvDir {
    return (Join-Path (Resolve-FreefallHome) "qwen-asr-venv")
}

function Find-SystemCurl {
    if ($env:SystemRoot) {
        $sysCurl = Join-Path $env:SystemRoot "System32\curl.exe"
        if (Test-Path -LiteralPath $sysCurl -PathType Leaf) {
            return $sysCurl
        }
    }
    $cmd = Get-Command "curl.exe" -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) {
        return $cmd.Source
    }
    return ""
}

function Find-UvExe {
    $uvCmd = Get-Command "uv.exe" -ErrorAction SilentlyContinue
    if ($uvCmd -and $uvCmd.Source) {
        return $uvCmd.Source
    }
    $homeDir = $env:USERPROFILE
    if (-not $homeDir) { $homeDir = $HOME }
    $probePaths = @(
        (Join-Path $homeDir ".local\bin\uv.exe"),
        (Join-Path $homeDir ".cargo\bin\uv.exe"),
        (Join-Path (Resolve-FreefallHome) "tools\uv.exe")
    )
    foreach ($p in $probePaths) {
        if ($p -and (Test-Path -LiteralPath $p -PathType Leaf)) {
            return $p
        }
    }
    return ""
}

function Test-PythonCandidate([string]$ExePath, [bool]$RequireEnsurePip) {
    if (-not $ExePath -or -not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
        return $null
    }
    # Skip Windows Store alias stubs that open Microsoft Store instead of running Python.
    if ($ExePath -match "\\Microsoft\\WindowsApps\\") {
        return $null
    }
    $imports = if ($RequireEnsurePip) { "import sys, venv, ensurepip" } else { "import sys, venv" }
    $probe = Invoke-NativeCapture $ExePath @("-c", "$imports; v = sys.version_info; print(f'{v[0]}.{v[1]}|{sys.base_executable or sys.executable}')")
    if ($probe.Code -ne 0 -or -not $probe.Output) { return $null }
    $lastLine = ($probe.Output | Select-Object -Last 1)
    if (-not $lastLine) { return $null }
    $parts = $lastLine.ToString().Trim().Split("|", 2)
    if ($parts.Count -ne 2) { return $null }
    try {
        $ver = [Version]$parts[0]
    } catch {
        return $null
    }
    if ($ver -lt [Version]"3.10" -or $ver -ge [Version]"3.14") {
        return $null
    }
    $baseExe = $parts[1].Trim()
    if ($baseExe -and (Test-Path -LiteralPath $baseExe -PathType Leaf) -and ($baseExe -notmatch "\\Microsoft\\WindowsApps\\")) {
        return @{ Exe = $baseExe; Version = $parts[0] }
    }
    return @{ Exe = $ExePath; Version = $parts[0] }
}

function Find-BasePython([string]$ExplicitPython, [bool]$RequireEnsurePip, [string]$ManagedPyRoot) {
    $candidates = New-Object System.Collections.Generic.List[string]

    if ($ExplicitPython -and $ExplicitPython.Trim()) {
        $candidates.Add($ExplicitPython.Trim())
    }

    # 1. Freefall-managed isolated Python 3.13 (installed by an earlier auto-setup run or user).
    if ($ManagedPyRoot) {
        $candidates.Add((Join-Path $ManagedPyRoot "python.exe"))
    }
    $candidates.Add((Join-Path (Resolve-FreefallHome) "python-3.13\python.exe"))

    # 2. Freefall repo .venv relative to script location.
    if ($PSScriptRoot) {
        $repoRoot = Split-Path -Parent $PSScriptRoot
        if ($repoRoot) {
            $candidates.Add((Join-Path $repoRoot ".venv\Scripts\python.exe"))
        }
    }

    # 3. Windows py launcher (prefer 3.13, then 3.12, 3.11, 3.10).
    $pyLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($tag in @("-3.13", "-3.12", "-3.11", "-3.10")) {
            $res = Invoke-NativeCapture $pyLauncher.Source @($tag, "-c", "import sys; print(sys.executable)")
            if ($res.Code -eq 0 -and $res.Output) {
                $p = ($res.Output | Select-Object -Last 1).ToString().Trim()
                if ($p) { $candidates.Add($p) }
            }
        }
    }

    # 4. python / python3 on PATH and standard per-user / per-machine install locations.
    foreach ($name in @("python.exe", "python3.exe")) {
        $cmds = Get-Command $name -All -ErrorAction SilentlyContinue
        foreach ($c in $cmds) {
            if ($c.Source) { $candidates.Add($c.Source) }
        }
    }
    if ($env:LOCALAPPDATA) {
        foreach ($sub in @(
            "Programs\Python\Python313\python.exe",
            "Programs\Python\Python312\python.exe",
            "Programs\Python\Python311\python.exe"
        )) {
            $candidates.Add((Join-Path $env:LOCALAPPDATA $sub))
        }
    }
    if ($env:ProgramFiles) {
        foreach ($sub in @(
            "Python313\python.exe",
            "Python312\python.exe",
            "Python311\python.exe"
        )) {
            $candidates.Add((Join-Path $env:ProgramFiles $sub))
        }
    }
    foreach ($rootPy in @("C:\Python313\python.exe", "C:\Python312\python.exe")) {
        $candidates.Add($rootPy)
    }

    $seen = New-Object "System.Collections.Generic.HashSet[string]" ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($cand in $candidates) {
        if (-not $cand -or -not $seen.Add($cand)) { continue }
        $info = Test-PythonCandidate $cand $RequireEnsurePip
        if ($info) { return $info }
    }
    return $null
}

function Test-VerifiedPythonInstaller([string]$FilePath, [string]$Label) {
    if (-not $FilePath -or -not (Test-Path -LiteralPath $FilePath -PathType Leaf)) {
        return $false
    }
    $size = (Get-Item -LiteralPath $FilePath).Length
    if ($size -lt 10485760) {
        Write-Warn "$Label is unexpectedly small ($size bytes); skipping."
        return $false
    }
    $sig = Get-AuthenticodeSignature -FilePath $FilePath
    if (-not $sig -or $sig.Status -ne "Valid" -or -not $sig.SignerCertificate -or ($sig.SignerCertificate.Subject -notmatch "Python Software Foundation")) {
        $statusText = if ($sig) { $sig.Status } else { "Unknown" }
        Write-Warn "$Label failed Python Software Foundation signature check ($statusText); skipping."
        return $false
    }
    return $true
}

function Find-LocalPythonInstaller([string]$ExplicitPath, [string]$Arch) {
    if ($ExplicitPath -and $ExplicitPath.Trim()) {
        $full = [System.IO.Path]::GetFullPath($ExplicitPath.Trim())
        if (Test-VerifiedPythonInstaller -FilePath $full -Label "Explicit -PythonInstaller ($full)") {
            return $full
        }
        throw "The specified -PythonInstaller failed verification (must be a valid PSF-signed Python 3.13 installer): $full"
    }

    $homeDir = $env:USERPROFILE
    if (-not $homeDir) { $homeDir = $HOME }
    $ffHome = Resolve-FreefallHome
    $scanDirs = New-Object System.Collections.Generic.List[string]
    $scanDirs.Add((Join-Path $ffHome "downloads"))
    $scanDirs.Add($ffHome)
    # Include the real Windows Downloads folder even if redirected to another drive (e.g. D:\Downloads).
    try {
        $shellFolders = Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" -ErrorAction SilentlyContinue
        if ($shellFolders) {
            $dlRaw = $shellFolders."{374DE290-123F-4565-9164-39C4925E467B}"
            if ($dlRaw) {
                $scanDirs.Add([System.Environment]::ExpandEnvironmentVariables($dlRaw.ToString()))
            }
        }
    } catch {}
    $scanDirs.Add((Join-Path $homeDir "Downloads"))
    $scanDirs.Add((Join-Path $homeDir "Desktop"))

    $pattern = "^python-(3\.13\.\d+)-$([regex]::Escape($Arch))(?: \(\d+\))?\.exe$"
    $matches = New-Object System.Collections.Generic.List[object]
    $seenDirs = New-Object "System.Collections.Generic.HashSet[string]" ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($dir in $scanDirs) {
        if (-not $dir -or -not $seenDirs.Add($dir) -or -not (Test-Path -LiteralPath $dir -PathType Container)) {
            continue
        }
        $files = Get-ChildItem -LiteralPath $dir -Filter "python-3.13*.exe" -File -ErrorAction SilentlyContinue
        foreach ($f in $files) {
            $m = [regex]::Match($f.Name, $pattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
            if ($m.Success) {
                try {
                    $v = [Version]$m.Groups[1].Value
                    $matches.Add([PSCustomObject]@{
                        Path = $f.FullName
                        Version = $v
                        Size = $f.Length
                        Mtime = $f.LastWriteTimeUtc
                    })
                } catch {}
            }
        }
    }

    if ($matches.Count -eq 0) {
        return ""
    }
    $ordered = $matches | Sort-Object -Property @{ Expression = "Version"; Descending = $true }, @{ Expression = "Mtime"; Descending = $true }
    foreach ($item in $ordered) {
        if (Test-VerifiedPythonInstaller -FilePath $item.Path -Label "Local installer ($($item.Path))") {
            Write-Info "Found verified local Python $($item.Version) installer: $($item.Path) ($([Math]::Round($item.Size / 1MB, 1)) MB)."
            return $item.Path
        }
    }
    return ""
}

function Install-PythonFromExe([string]$InstallerPath, [string]$TargetDir) {
    New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
    Write-Info "Installing isolated Python 3.13 silently to $TargetDir (no PATH changes)..."
    $argList = @(
        "/quiet",
        "InstallAllUsers=0",
        "TargetDir=`"$TargetDir`"",
        "PrependPath=0",
        "Include_pip=1",
        "Include_launcher=0",
        "Include_test=0",
        "Include_doc=0",
        "Include_tcltk=0",
        "Shortcuts=0"
    )
    $proc = Start-Process -FilePath $InstallerPath -ArgumentList $argList -Wait -PassThru
    if ($proc.ExitCode -eq 0) {
        $found = Find-BasePython "" $true $TargetDir
        if ($found) {
            Write-Info "Python $($found.Version) installed and ready ($($found.Exe))."
            return $found
        }
    } else {
        Write-Warn "Silent Python 3.13 installer exited with code $($proc.ExitCode)."
    }
    return $null
}

function Download-FileHttps([string]$Url, [string]$OutFile, [string]$Label) {
    Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
    $curlExe = Find-SystemCurl
    if ($curlExe) {
        # Strict HTTPS-only, 10s connect timeout, auto-abort if speed drops below 20 KB/s for 15s, live progress bar.
        $rc = Invoke-Native $curlExe @(
            "--fail",
            "--location",
            "--proto", "=https",
            "--proto-redir", "=https",
            "--connect-timeout", "10",
            "--max-time", "180",
            "--speed-limit", "20480",
            "--speed-time", "15",
            "--progress-bar",
            "--output", $OutFile,
            $Url
        )
        if ($rc -eq 0 -and (Test-Path -LiteralPath $OutFile -PathType Leaf)) {
            return $true
        }
        Write-Warn "$Label failed or stalled (curl exit $rc); switching to next source..."
        Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
        return $false
    }

    $prevProgress = $ProgressPreference
    $ProgressPreference = "SilentlyContinue"
    try {
        Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing -TimeoutSec 30
        return (Test-Path -LiteralPath $OutFile -PathType Leaf)
    } catch {
        Write-Warn "$Label download failed: $($_.Exception.Message)"
        Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
        return $false
    } finally {
        $ProgressPreference = $prevProgress
    }
}

function New-VenvWithUv([string]$UvExe, [string]$TargetVenv, $LocalPy, [string]$MirrorPref) {
    if ($LocalPy) {
        Write-Info "Creating venv with uv using Python $($LocalPy.Version) ($($LocalPy.Exe))..."
        if ((Invoke-Native $UvExe @("venv", "--seed", "--python", $LocalPy.Exe, $TargetVenv)) -eq 0) {
            return $true
        }
        Write-Warn "uv venv with local Python failed; falling back to uv-managed Python 3.13 download..."
    }

    # Automatically fetch standalone Python 3.13 via uv (China mirrors first by default).
    $cnMirrors = @(
        @{ Name = "NJU China Mirror (Python 3.13)"; Url = "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/" },
        @{ Name = "npmmirror China Mirror (Python 3.13)"; Url = "https://registry.npmmirror.com/-/binary/python-build-standalone/" }
    )
    $officialMirror = @(
        @{ Name = "Official standalone Python 3.13"; Url = "" }
    )
    $pyMirrors = if ($MirrorPref -eq "official") { $officialMirror + $cnMirrors } else { $cnMirrors + $officialMirror }

    $prevMirror = $env:UV_PYTHON_INSTALL_MIRROR
    try {
        foreach ($m in $pyMirrors) {
            Write-Info "Auto-downloading Python 3.13 via uv ($($m.Name))..."
            if ($m.Url) {
                $env:UV_PYTHON_INSTALL_MIRROR = $m.Url
            } else {
                Remove-Item Env:UV_PYTHON_INSTALL_MIRROR -ErrorAction SilentlyContinue
            }
            $env:UV_HTTP_TIMEOUT = "20"
            if (Test-Path -LiteralPath $TargetVenv) {
                Remove-Item -LiteralPath $TargetVenv -Recurse -Force -ErrorAction SilentlyContinue
            }
            $rc = Invoke-Native $UvExe @("venv", "--seed", "--python", "3.13", $TargetVenv)
            if ($rc -eq 0 -and (Test-Path -LiteralPath (Join-Path $TargetVenv "Scripts\python.exe") -PathType Leaf)) {
                Write-Info "Python 3.13 venv ready via $($m.Name)."
                return $true
            }
            Write-Warn "$($m.Name) failed (exit $rc); trying next source..."
        }
    } finally {
        if ($null -ne $prevMirror -and $prevMirror -ne "") {
            $env:UV_PYTHON_INSTALL_MIRROR = $prevMirror
        } else {
            Remove-Item Env:UV_PYTHON_INSTALL_MIRROR -ErrorAction SilentlyContinue
        }
    }
    return $false
}

function Download-VerifiedPythonInstaller([string]$Version, [string]$Arch, [string]$OutFile, [string]$MirrorPref) {
    $fileName = "python-$Version-$Arch.exe"
    $cnSources = @(
        @{ Name = "Huawei Cloud China Mirror ($Version)"; Url = "https://mirrors.huaweicloud.com/python/$Version/$fileName" },
        @{ Name = "npmmirror China Mirror ($Version)"; Url = "https://registry.npmmirror.com/-/binary/python/$Version/$fileName" }
    )
    $officialSources = @(
        @{ Name = "Official python.org ($Version)"; Url = "https://www.python.org/ftp/python/$Version/$fileName" }
    )
    $sources = if ($MirrorPref -eq "official") { $officialSources + $cnSources } else { $cnSources + $officialSources }

    foreach ($src in $sources) {
        Write-Info "Downloading Python $Version ($Arch) from $($src.Name)..."
        if (-not (Download-FileHttps -Url $src.Url -OutFile $OutFile -Label $src.Name)) {
            continue
        }
        if (-not (Test-VerifiedPythonInstaller -FilePath $OutFile -Label $src.Name)) {
            Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
            continue
        }
        $size = (Get-Item -LiteralPath $OutFile).Length
        Write-Info "Verified PSF-signed installer from $($src.Name) ($([Math]::Round($size / 1MB, 1)) MB)."
        return $true
    }
    return $false
}

function Install-ManagedPython313([string]$TargetDir, [string]$Version, [string]$MirrorPref, [string]$ExplicitInstaller, [bool]$SkipLocalScan = $false) {
    Write-Step "Auto-installing isolated Python 3.13 (China mirrors first by default)"
    $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }

    # 1. Reuse a pre-downloaded local installer if not already checked (0 bytes downloaded).
    if (-not $SkipLocalScan) {
        $localExe = Find-LocalPythonInstaller -ExplicitPath $ExplicitInstaller -Arch $arch
        if ($localExe) {
            $installed = Install-PythonFromExe -InstallerPath $localExe -TargetDir $TargetDir
            if ($installed) {
                return $installed
            }
        }
    }

    # 2. Download verified PSF-signed installer (China mirrors first by default, with low-speed failover).
    $installerTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("freefall-python-$Version-$arch-" + $PID + ".exe")
    try {
        $downloaded = Download-VerifiedPythonInstaller -Version $Version -Arch $arch -OutFile $installerTmp -MirrorPref $MirrorPref
        if (-not $downloaded -and $Version -ne "3.13.3") {
            Write-Warn "Python $Version was unavailable or slow across mirrors; retrying with Python 3.13.3..."
            $downloaded = Download-VerifiedPythonInstaller -Version "3.13.3" -Arch $arch -OutFile $installerTmp -MirrorPref $MirrorPref
        }
        if ($downloaded) {
            $installed = Install-PythonFromExe -InstallerPath $installerTmp -TargetDir $TargetDir
            if ($installed) {
                return $installed
            }
        }
    } finally {
        Remove-Item -LiteralPath $installerTmp -Force -ErrorAction SilentlyContinue
    }

    # 3. Final fallback: winget per-user Python 3.13 install.
    $winget = Get-Command "winget.exe" -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Info "Trying winget to install Python 3.13 for current user..."
        $rc = Invoke-Native $winget.Source @(
            "install", "-e", "--id", "Python.Python.3.13",
            "--scope", "user", "--silent",
            "--accept-package-agreements", "--accept-source-agreements"
        )
        if ($rc -eq 0) {
            $found = Find-BasePython "" $true $TargetDir
            if ($found) {
                Write-Info "Python $($found.Version) installed via winget ($($found.Exe))."
                return $found
            }
        } else {
            Write-Warn "winget install exited with code $rc."
        }
    }
    return $null
}

function Detect-TorchFlavor([string]$Requested) {
    if ($Requested -eq "cpu") {
        return @{ Tag = "cpu"; Label = "CPU (requested)" }
    }
    $smi = Get-Command "nvidia-smi.exe" -ErrorAction SilentlyContinue
    if (-not $smi) {
        if ($Requested -eq "cuda") {
            Write-Warn "nvidia-smi not found; falling back to CPU build."
        }
        return @{ Tag = "cpu"; Label = "CPU (no NVIDIA GPU detected)" }
    }
    $gpuRes = Invoke-NativeCapture $smi.Source @("--query-gpu=name,memory.total", "--format=csv,noheader,nounits")
    $sumRes = Invoke-NativeCapture $smi.Source @()
    if ($gpuRes.Code -ne 0 -or -not $gpuRes.Output) {
        return @{ Tag = "cpu"; Label = "CPU (nvidia-smi unavailable)" }
    }
    $gpuLine = ($gpuRes.Output | Select-Object -First 1).ToString()
    $summary = ($sumRes.Output | Out-String)
    $cols = $gpuLine.Split(",")
    $gpuName = $cols[0].Trim()
    $vramMb = 0
    if ($cols.Count -ge 2) { [void][int]::TryParse($cols[1].Trim(), [ref]$vramMb) }
    if ($Requested -eq "auto" -and $vramMb -gt 0 -and $vramMb -lt 2048) {
        Write-Warn "Detected $gpuName with ${vramMb} MB VRAM (< 2 GB); using CPU build."
        return @{ Tag = "cpu"; Label = "CPU (low GPU VRAM: ${vramMb} MB)" }
    }
    $cudaMatch = [regex]::Match($summary, "CUDA Version:\s*(\d+)\.(\d+)")
    if ($cudaMatch.Success) {
        $major = [int]$cudaMatch.Groups[1].Value
        $minor = [int]$cudaMatch.Groups[2].Value
        if ($major -gt 12 -or ($major -eq 12 -and $minor -ge 4)) {
            return @{ Tag = "cu124"; Label = "CUDA 12.4 ($gpuName, ${vramMb} MB VRAM, driver CUDA $major.$minor)" }
        }
        if ($major -eq 12 -and $minor -ge 1) {
            return @{ Tag = "cu121"; Label = "CUDA 12.1 ($gpuName, ${vramMb} MB VRAM, driver CUDA $major.$minor)" }
        }
        if ($major -eq 11 -and $minor -ge 8) {
            return @{ Tag = "cu118"; Label = "CUDA 11.8 ($gpuName, ${vramMb} MB VRAM, driver CUDA $major.$minor)" }
        }
        Write-Warn "Detected $gpuName with older CUDA driver $major.$minor (< 11.8); using CPU build."
        return @{ Tag = "cpu"; Label = "CPU (driver CUDA $major.$minor < 11.8)" }
    }
    return @{ Tag = "cu124"; Label = "CUDA 12.4 ($gpuName)" }
}

function Build-TorchSources([string]$Tag, [string]$MirrorPref) {
    $cnSources = @(
        @{
            Name = "Aliyun China Mirror ($Tag)"
            IsMirror = $true
            IndexUrl = "https://mirrors.aliyun.com/pytorch-wheels/$Tag"
            ExtraIndexUrl = "https://mirrors.aliyun.com/pypi/simple"
        },
        @{
            Name = "SJTU + Tsinghua TUNA China Mirror ($Tag)"
            IsMirror = $true
            IndexUrl = "https://mirror.sjtu.edu.cn/pytorch-wheels/$Tag"
            ExtraIndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple"
        }
    )
    $officialSources = @(
        @{
            Name = "Official PyTorch ($Tag)"
            IsMirror = $false
            IndexUrl = "https://download.pytorch.org/whl/$Tag"
            ExtraIndexUrl = "https://pypi.org/simple"
        }
    )
    if ($MirrorPref -eq "official") {
        return ($officialSources + $cnSources)
    }
    return ($cnSources + $officialSources)
}

function Invoke-PackageInstall {
    param(
        [string]$UvExe,
        [string]$VenvPython,
        [string[]]$Packages,
        [array]$Sources,
        [string]$ConstraintFile = "",
        [switch]$UnsafeBestMatch
    )
    foreach ($src in $Sources) {
        Write-Info "Trying $($src.Name): $($src.IndexUrl)"
        $argsList = New-Object System.Collections.Generic.List[string]
        if ($UvExe) {
            $argsList.Add("pip")
            $argsList.Add("install")
            $argsList.Add("--python")
            $argsList.Add($VenvPython)
            $argsList.Add("--index-url")
            $argsList.Add($src.IndexUrl)
            if ($src.ExtraIndexUrl) {
                $argsList.Add("--extra-index-url")
                $argsList.Add($src.ExtraIndexUrl)
            }
            if ($UnsafeBestMatch) {
                $argsList.Add("--index-strategy")
                $argsList.Add("unsafe-best-match")
            }
            if ($ConstraintFile) {
                $argsList.Add("-c")
                $argsList.Add($ConstraintFile)
            }
            foreach ($pkg in $Packages) { $argsList.Add($pkg) }
            $env:UV_HTTP_TIMEOUT = "20"
            $rc = Invoke-Native $UvExe $argsList.ToArray()
        } else {
            $argsList.Add("-m")
            $argsList.Add("pip")
            $argsList.Add("install")
            $argsList.Add("--disable-pip-version-check")
            $argsList.Add("--retries")
            $argsList.Add("1")
            $argsList.Add("--timeout")
            $argsList.Add("20")
            $argsList.Add("--upgrade-strategy")
            $argsList.Add("only-if-needed")
            $argsList.Add("--index-url")
            $argsList.Add($src.IndexUrl)
            if ($src.ExtraIndexUrl) {
                $argsList.Add("--extra-index-url")
                $argsList.Add($src.ExtraIndexUrl)
            }
            if ($ConstraintFile) {
                $argsList.Add("-c")
                $argsList.Add($ConstraintFile)
            }
            foreach ($pkg in $Packages) { $argsList.Add($pkg) }
            $rc = Invoke-Native $VenvPython $argsList.ToArray()
        }
        if ($rc -eq 0) {
            Write-Info "Succeeded via $($src.Name)."
            return $src
        }
        Write-Warn "$($src.Name) failed (exit $rc); trying next mirror..."
    }
    return $null
}

function Finish-Exit([int]$Code) {
    if (-not $NonInteractive) {
        Write-Host ""
        if ($Code -eq 0) {
            Write-Host "Setup complete. Press Enter to close this window..." -ForegroundColor Green
        } else {
            Write-Host "Setup failed (exit $Code). Press Enter to close this window..." -ForegroundColor Yellow
        }
        try { [void](Read-Host) } catch {}
    }
    exit $Code
}

$constraintTmp = $null
try {
    if (-not $VenvDir -or -not $VenvDir.Trim()) {
        $VenvDir = Resolve-DefaultVenvDir
    }
    $VenvDir = [System.IO.Path]::GetFullPath($VenvDir.Trim())
    $venvPy = Join-Path $VenvDir "Scripts\python.exe"
    $readyMarker = Join-Path $VenvDir ".freefall-qwen-asr-ready"
    $parentDir = Split-Path -Parent $VenvDir
    $managedPyDir = if ($parentDir) { Join-Path $parentDir "python-3.13" } else { Join-Path (Resolve-FreefallHome) "python-3.13" }

    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  Freefall Qwen3-ASR Local Runtime Auto-Setup" -ForegroundColor Cyan
    Write-Host "  Target: $VenvDir" -ForegroundColor Cyan
    Write-Host "  Mirror priority: $MirrorPreference" -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan

    if (-not $Force -and (Test-Path -LiteralPath $venvPy -PathType Leaf) -and (Test-Path -LiteralPath $readyMarker -PathType Leaf)) {
        Write-Step "Verifying existing Qwen3-ASR environment"
        $check = Invoke-NativeCapture $venvPy @("-c", "import torch, qwen_asr; print(f'torch={torch.__version__} cuda={torch.cuda.is_available()}')")
        if ($check.Code -eq 0 -and $check.Output) {
            Write-Info "Already installed and verified: $(($check.Output | Select-Object -Last 1).ToString().Trim())"
            Finish-Exit 0
        }
        Write-Warn "Existing environment check failed; repairing..."
    }

    # Remove stale marker until the final import check succeeds.
    Remove-Item -LiteralPath $readyMarker -Force -ErrorAction SilentlyContinue

    Write-Step "Detecting hardware and package installer"
    $flavor = Detect-TorchFlavor $Device
    Write-Info "Compute backend: $($flavor.Label)"
    $uvExe = Find-UvExe
    if ($uvExe) {
        Write-Info "Installer: uv ($uvExe)"
    } else {
        Write-Info "Installer: pip (python -m pip)"
    }

    Write-Step "Preparing isolated Python 3.13 environment"
    if ($parentDir) {
        New-Item -ItemType Directory -Force -Path $parentDir | Out-Null
    }
    if ($Force -and (Test-Path -LiteralPath $VenvDir)) {
        Write-Info "Removing existing environment (-Force)..."
        Remove-Item -LiteralPath $VenvDir -Recurse -Force
    }
    # If an incomplete venv already exists with an unsupported Python (e.g. 3.14), replace it automatically.
    if (Test-Path -LiteralPath $venvPy -PathType Leaf) {
        $existingVenvInfo = Test-PythonCandidate $venvPy $false
        if (-not $existingVenvInfo) {
            Write-Warn "Existing incomplete venv uses an incompatible Python version; recreating with Python 3.13..."
            Remove-Item -LiteralPath $VenvDir -Recurse -Force
        }
    }
    if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
        $needEnsurePip = -not [bool]$uvExe
        $basePy = Find-BasePython $BasePython $needEnsurePip $managedPyDir

        # If no compatible Python is installed yet, reuse any local pre-downloaded Python 3.13 installer first.
        if (-not $basePy) {
            $localExe = Find-LocalPythonInstaller -ExplicitPath $PythonInstaller -Arch $arch
            if ($localExe) {
                $basePy = Install-PythonFromExe -InstallerPath $localExe -TargetDir $managedPyDir
            }
        }

        $created = $false
        if ($uvExe) {
            $created = New-VenvWithUv -UvExe $uvExe -TargetVenv $VenvDir -LocalPy $basePy -MirrorPref $MirrorPreference
        }
        if (-not $created) {
            if (-not $basePy) {
                $basePy = Find-BasePython $BasePython $true $managedPyDir
            }
            if (-not $basePy) {
                $basePy = Install-ManagedPython313 -TargetDir $managedPyDir -Version $PythonVersion -MirrorPref $MirrorPreference -ExplicitInstaller $PythonInstaller -SkipLocalScan $true
            }
            if (-not $basePy) {
                throw "Could not automatically download or install Python 3.13. Place python-3.13.*-$arch.exe in Downloads or ~/.freefall/downloads and retry."
            }
            Write-Info "Creating venv with Python $($basePy.Version) ($($basePy.Exe))..."
            if ($uvExe) {
                $rc = Invoke-Native $uvExe @("venv", "--seed", "--python", $basePy.Exe, $VenvDir)
            } else {
                $rc = Invoke-Native $basePy.Exe @("-m", "venv", $VenvDir)
            }
            if ($rc -ne 0) {
                throw "Failed to create Python virtual environment at $VenvDir (exit $rc)"
            }
        }
    }
    if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
        throw "Virtual environment python not found at $venvPy"
    }

    $tag = $flavor.Tag
    $torchSources = Build-TorchSources -Tag $tag -MirrorPref $MirrorPreference

    $orderHint = if ($MirrorPreference -eq "official") { "official first, China mirror fallback" } else { "China mirrors first, official fallback" }
    Write-Step "Installing PyTorch ($tag): $orderHint"
    $winningTorch = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Packages @("torch") -Sources $torchSources
    if (-not $winningTorch -and $tag -ne "cpu") {
        Write-Warn "CUDA PyTorch ($tag) failed on all sources; retrying with CPU PyTorch..."
        $cpuSources = Build-TorchSources -Tag "cpu" -MirrorPref $MirrorPreference
        $winningTorch = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Packages @("torch") -Sources $cpuSources
    }
    if (-not $winningTorch) {
        throw "Could not install PyTorch from China mirrors or official sources. Check your network and try again."
    }

    # Pin the installed torch build (preserving +cu124/+cpu) AND keep the winning
    # PyTorch wheel index as ExtraIndexUrl so uv/pip never fail or overwrite CUDA
    # torch with a CPU wheel while resolving qwen-asr dependencies.
    $verRes = Invoke-NativeCapture $venvPy @("-c", "import torch; print(torch.__version__)")
    if ($verRes.Code -ne 0 -or -not $verRes.Output) {
        throw "PyTorch installed but failed to report its version."
    }
    $installedTorch = ($verRes.Output | Select-Object -Last 1).ToString().Trim()
    Write-Info "Installed torch==$installedTorch"
    $constraintTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("freefall-torch-pin-" + $PID + ".txt")
    Set-Content -LiteralPath $constraintTmp -Value "torch==$installedTorch" -Encoding Ascii

    $torchWheelIdx = $winningTorch.IndexUrl
    if ($MirrorPreference -eq "china" -or $winningTorch.IsMirror) {
        $pypiSources = @(
            @{ Name = "Tsinghua TUNA China Mirror"; IndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple"; ExtraIndexUrl = $torchWheelIdx },
            @{ Name = "Aliyun China Mirror"; IndexUrl = "https://mirrors.aliyun.com/pypi/simple"; ExtraIndexUrl = $torchWheelIdx },
            @{ Name = "Official PyPI"; IndexUrl = "https://pypi.org/simple"; ExtraIndexUrl = $torchWheelIdx }
        )
    } else {
        $pypiSources = @(
            @{ Name = "Official PyPI"; IndexUrl = "https://pypi.org/simple"; ExtraIndexUrl = $torchWheelIdx },
            @{ Name = "Tsinghua TUNA China Mirror"; IndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple"; ExtraIndexUrl = $torchWheelIdx },
            @{ Name = "Aliyun China Mirror"; IndexUrl = "https://mirrors.aliyun.com/pypi/simple"; ExtraIndexUrl = $torchWheelIdx }
        )
    }

    Write-Step "Installing qwen-asr (preserving torch==$installedTorch)"
    $winningQwen = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Packages @("qwen-asr") -Sources $pypiSources -ConstraintFile $constraintTmp -UnsafeBestMatch
    if (-not $winningQwen) {
        throw "Could not install qwen-asr from China mirrors or official PyPI. Check your network and try again."
    }

    Write-Step "Verifying Qwen3-ASR runtime"
    $verifyRes = Invoke-NativeCapture $venvPy @("-c", "import torch, qwen_asr; print(f'torch={torch.__version__} cuda={torch.cuda.is_available()}')")
    if ($verifyRes.Code -ne 0 -or -not $verifyRes.Output) {
        throw "Verification failed when importing torch and qwen_asr."
    }
    $verify = ($verifyRes.Output | Select-Object -Last 1).ToString().Trim()
    Write-Info "Verified: $verify"
    Set-Content -LiteralPath $readyMarker -Value "$verify" -Encoding Ascii
    Write-Host ""
    Write-Host "Qwen3-ASR runtime is ready! Return to Freefall Settings > Voice to use Qwen3-ASR." -ForegroundColor Green
    Finish-Exit 0
} catch {
    Write-Fail $_.Exception.Message
    Finish-Exit 1
} finally {
    if ($constraintTmp) {
        Remove-Item -LiteralPath $constraintTmp -Force -ErrorAction SilentlyContinue
    }
}
