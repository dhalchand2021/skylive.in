<#
.SYNOPSIS
  Automatically set up an isolated Python 3.13 runtime (~/.freefall/qwen-asr-venv)
  with PyTorch and qwen-asr for Freefall's local Qwen3-ASR speech models.

.DESCRIPTION
  - Zero manual prerequisites:
    1. Reuses an already-installed 64-bit Python 3.10-3.13 if present (checks
       ~/.freefall/python-3.13, Windows Registry PEP 514 HKCU/HKLM, Uninstall
       Registry, Python Install Manager, Store Appx, py launcher, PATH, and
       standard install folders).
    2. Auto-detects a pre-downloaded PSF-signed Python 3.13 installer
       (python-3.13.*-amd64.exe / arm64.exe) in ~/.freefall/downloads, ~/.freefall,
       Downloads, Desktop, or -PythonInstaller, verifies its Python Software Foundation
       Authenticode signature, and silently installs it into ~/.freefall/python-3.13.
    3. If MSI/WiX installer conflicts with an existing installation or no local
       installer exists, downloads a SHA-256-verified portable standalone CPython 3.13
       archive (NJU / npmmirror China mirrors first, GitHub fallback) and extracts it
       directly into ~/.freefall/python-3.13 without touching Registry or PATH.
  - Auto-detects NVIDIA GPU + CUDA driver via nvidia-smi (cu128 for RTX 50 / CUDA 12.8+,
    cu124 / cu121 / cu118 for older drivers, CPU fallback).
  - Installs PyTorch directly from isolated PyTorch wheel indexes (NJU China mirror ->
    Official PyTorch -> Aliyun fallback, with resumable curl progress bar, SHA-256
    verification, and 100 KB/s low-speed auto-failover) so PyPI CPU torch versions
    never shadow CUDA wheels or trigger 403 errors.
  - Installs qwen-asr and torch runtime dependencies from Huawei Cloud PyPI -> NJU PyPI
    -> USTC PyPI -> Tsinghua TUNA -> Official PyPI -> Aliyun PyPI with torch pinned.
  - Verifies `import torch, qwen_asr` (plus CUDA kernel smoke test when GPU is active)
    before writing `.freefall-qwen-asr-ready`.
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

$script:LastNativeCode = 0

function Invoke-Native([string]$Exe, [string[]]$ArgList = @()) {
    # Do NOT pipe through Out-Host and do NOT emit to the PowerShell output pipeline:
    # keeping direct console inheritance preserves TTY detection so curl, pip and uv
    # render live download progress bars & speeds while storing a clean [int] exit code.
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $global:LASTEXITCODE = 0
    $script:LastNativeCode = 0
    try {
        if ($ArgList -and $ArgList.Count -gt 0) {
            & $Exe @ArgList
        } else {
            & $Exe
        }
        $script:LastNativeCode = [int]$LASTEXITCODE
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
        return @{ Code = [int]$LASTEXITCODE; Output = $out }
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

function Find-SystemTool([string]$Name) {
    if ($env:SystemRoot) {
        $sysPath = Join-Path $env:SystemRoot ("System32\" + $Name)
        if (Test-Path -LiteralPath $sysPath -PathType Leaf) {
            return $sysPath
        }
    }
    $cmd = Get-Command $Name -ErrorAction SilentlyContinue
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

function Test-PythonCandidate([string]$ExePath, [bool]$RequireEnsurePip, [bool]$VerboseSkip = $false) {
    if (-not $ExePath -or -not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
        return $null
    }
    # Skip Windows Store alias stubs that open Microsoft Store instead of running Python.
    if ($ExePath -match "\\Microsoft\\WindowsApps\\") {
        return $null
    }
    $code = "import sys, importlib.util; v = sys.version_info; bits = 64 if sys.maxsize > 2**32 else 32; hv = 1 if importlib.util.find_spec('venv') else 0; hp = 1 if importlib.util.find_spec('ensurepip') else 0; base = getattr(sys, '_base_executable', None) or sys.executable; print(f'{v[0]}.{v[1]}|{bits}|{hv}|{hp}|{base}')"
    $probe = Invoke-NativeCapture $ExePath @("-c", $code)
    if ($probe.Code -ne 0 -or -not $probe.Output) {
        if ($VerboseSkip) { Write-Warn "Skipping unreadable Python candidate: $ExePath" }
        return $null
    }
    $lastLine = ($probe.Output | Select-Object -Last 1)
    if (-not $lastLine) { return $null }
    $parts = $lastLine.ToString().Trim().Split("|", 5)
    if ($parts.Count -ne 5) { return $null }
    try {
        $ver = [Version]$parts[0]
    } catch {
        return $null
    }
    $bits = $parts[1].Trim()
    $hasVenv = ($parts[2].Trim() -eq "1")
    $hasEnsurePip = ($parts[3].Trim() -eq "1")
    $baseExe = $parts[4].Trim()

    if ($ver -lt [Version]"3.10" -or $ver -ge [Version]"3.14") {
        if ($VerboseSkip) { Write-Info "Skipping Python $($parts[0]) at $ExePath (Qwen3-ASR needs 3.10-3.13)." }
        return $null
    }
    if ([System.Environment]::Is64BitOperatingSystem -and $bits -ne "64") {
        if ($VerboseSkip) { Write-Warn "Skipping 32-bit Python $($parts[0]) at $ExePath (PyTorch requires 64-bit Python)." }
        return $null
    }
    if (-not $hasVenv) {
        if ($VerboseSkip) { Write-Warn "Skipping Python $($parts[0]) at $ExePath (missing venv module)." }
        return $null
    }
    if ($RequireEnsurePip -and -not $hasEnsurePip) {
        if ($VerboseSkip) { Write-Warn "Skipping Python $($parts[0]) at $ExePath (missing ensurepip/pip module)." }
        return $null
    }
    if ($baseExe -and (Test-Path -LiteralPath $baseExe -PathType Leaf) -and ($baseExe -notmatch "\\Microsoft\\WindowsApps\\")) {
        return @{ Exe = $baseExe; Version = $parts[0]; HasEnsurePip = $hasEnsurePip }
    }
    return @{ Exe = $ExePath; Version = $parts[0]; HasEnsurePip = $hasEnsurePip }
}

function Add-RegistryPythonCandidates([System.Collections.Generic.List[string]]$List) {
    # PEP 514 Windows Registry keys (covers any custom install path on C:/D:/E: and pymanager).
    $entries = New-Object System.Collections.Generic.List[object]
    foreach ($root in @("HKCU:\Software\Python\PythonCore", "HKLM:\Software\Python\PythonCore")) {
        if (-not (Test-Path -LiteralPath $root)) { continue }
        $subKeys = Get-ChildItem -LiteralPath $root -ErrorAction SilentlyContinue
        foreach ($sk in $subKeys) {
            $tag = $sk.PSChildName
            if ($tag -match "-32$") { continue }
            $m = [regex]::Match($tag, "^3\.(1[0-3])\b")
            if (-not $m.Success) { continue }
            $minor = [int]$m.Groups[1].Value
            $ip = Join-Path $sk.PSPath "InstallPath"
            if (-not (Test-Path -LiteralPath $ip)) { continue }
            $props = Get-ItemProperty -LiteralPath $ip -ErrorAction SilentlyContinue
            if (-not $props) { continue }
            $exePath = $props.ExecutablePath
            if ($exePath -and $exePath.ToString().Trim()) {
                $entries.Add([PSCustomObject]@{ Minor = $minor; Path = $exePath.ToString().Trim() })
            }
            $dirPath = $props."(default)"
            if ($dirPath -and $dirPath.ToString().Trim()) {
                $entries.Add([PSCustomObject]@{ Minor = $minor; Path = (Join-Path $dirPath.ToString().Trim() "python.exe") })
            }
        }
    }
    foreach ($e in ($entries | Sort-Object -Property Minor -Descending)) {
        $List.Add($e.Path)
    }

    # Uninstall registry InstallLocation (catches installs where PEP 514 tag differs).
    foreach ($uRoot in @(
        "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall",
        "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall"
    )) {
        if (-not (Test-Path -LiteralPath $uRoot)) { continue }
        $items = Get-ChildItem -LiteralPath $uRoot -ErrorAction SilentlyContinue
        foreach ($it in $items) {
            $p = Get-ItemProperty -LiteralPath $it.PSPath -ErrorAction SilentlyContinue
            if (-not $p -or -not $p.DisplayName -or -not $p.InstallLocation) { continue }
            if ($p.DisplayName.ToString() -match "^Python 3\.1[0-3]\." -and $p.DisplayName.ToString() -notmatch "32-bit") {
                $List.Add((Join-Path $p.InstallLocation.ToString().Trim() "python.exe"))
            }
        }
    }
}

function Find-BasePython([string]$ExplicitPython, [bool]$RequireEnsurePip, [string]$ManagedPyRoot, [bool]$VerboseSkip = $false) {
    $candidates = New-Object System.Collections.Generic.List[string]

    if ($ExplicitPython -and $ExplicitPython.Trim()) {
        $candidates.Add($ExplicitPython.Trim())
    }

    # 1. Freefall-managed isolated Python 3.13 (portable standalone or earlier auto-setup).
    if ($ManagedPyRoot) {
        $candidates.Add((Join-Path $ManagedPyRoot "python\python.exe"))
        $candidates.Add((Join-Path $ManagedPyRoot "python.exe"))
    }
    $ffPyRoot = Join-Path (Resolve-FreefallHome) "python-3.13"
    $candidates.Add((Join-Path $ffPyRoot "python\python.exe"))
    $candidates.Add((Join-Path $ffPyRoot "python.exe"))

    # 2. Freefall repo .venv relative to script location.
    if ($PSScriptRoot) {
        $repoRoot = Split-Path -Parent $PSScriptRoot
        if ($repoRoot) {
            $candidates.Add((Join-Path $repoRoot ".venv\Scripts\python.exe"))
        }
    }

    # 3. Windows Registry PEP 514 & Uninstall keys (finds any custom install path on any drive).
    Add-RegistryPythonCandidates $candidates

    # 4. Python Install Manager (pymanager) default directories.
    if ($env:LOCALAPPDATA) {
        $pyMgrRoot = Join-Path $env:LOCALAPPDATA "Python"
        if (Test-Path -LiteralPath $pyMgrRoot -PathType Container) {
            $dirs = Get-ChildItem -LiteralPath $pyMgrRoot -Directory -Filter "pythoncore-3.1*" -ErrorAction SilentlyContinue | Sort-Object Name -Descending
            foreach ($d in $dirs) {
                if ($d.Name -notmatch "-32$") {
                    $candidates.Add((Join-Path $d.FullName "python.exe"))
                }
            }
        }
    }

    # 5. Windows py launcher (prefer 3.13, then 3.12, 3.11, 3.10).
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

    # 6. python / python3 / python3.13 on PATH and standard install locations.
    foreach ($name in @("python3.13.exe", "python3.12.exe", "python.exe", "python3.exe")) {
        $cmds = Get-Command $name -All -ErrorAction SilentlyContinue
        foreach ($c in $cmds) {
            if ($c.Source) { $candidates.Add($c.Source) }
        }
    }
    if ($env:LOCALAPPDATA) {
        foreach ($sub in @(
            "Programs\Python\Python313\python.exe",
            "Programs\Python\Python312\python.exe",
            "Programs\Python\Python311\python.exe",
            "Programs\Python\Python310\python.exe"
        )) {
            $candidates.Add((Join-Path $env:LOCALAPPDATA $sub))
        }
    }
    if ($env:ProgramFiles) {
        foreach ($sub in @(
            "Python313\python.exe",
            "Python312\python.exe",
            "Python311\python.exe",
            "Python310\python.exe"
        )) {
            $candidates.Add((Join-Path $env:ProgramFiles $sub))
        }
    }
    foreach ($rootPy in @("C:\Python313\python.exe", "C:\Python312\python.exe", "D:\Python313\python.exe", "D:\Python312\python.exe")) {
        $candidates.Add($rootPy)
    }

    # 7. Microsoft Store Python Appx package (resolved via InstallLocation; never opens Store).
    try {
        foreach ($pkgName in @("PythonSoftwareFoundation.Python.3.13", "PythonSoftwareFoundation.Python.3.12", "PythonSoftwareFoundation.Python.3.11", "PythonSoftwareFoundation.Python.3.10")) {
            $pkg = Get-AppxPackage -Name $pkgName -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($pkg -and $pkg.InstallLocation) {
                $candidates.Add((Join-Path $pkg.InstallLocation "python.exe"))
            }
        }
    } catch {}

    $seen = New-Object "System.Collections.Generic.HashSet[string]" ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($cand in $candidates) {
        if (-not $cand -or -not $seen.Add($cand)) { continue }
        $info = Test-PythonCandidate $cand $RequireEnsurePip $VerboseSkip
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
        $found = Find-BasePython "" $true $TargetDir $true
        if ($found) {
            Write-Info "Python $($found.Version) installed and ready ($($found.Exe))."
            return $found
        }
        Write-Warn "Python installer exited 0 but did not populate $TargetDir (usually because another Python 3.13 is already registered on Windows)."
    } else {
        Write-Warn "Silent Python 3.13 installer exited with code $($proc.ExitCode)."
    }
    return $null
}

function Download-FileHttps {
    param(
        [string]$Url,
        [string]$OutFile,
        [string]$Label,
        [int]$MinBytesPerSec = 20480,
        [int]$MaxTimeSec = 180,
        [switch]$Resume
    )
    if (-not $Resume) {
        Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
    }
    $curlExe = Find-SystemTool "curl.exe"
    if ($curlExe) {
        # Strict HTTPS-only, 10s connect timeout, auto-abort if speed drops below MinBytesPerSec for 15s, live progress bar.
        $curlArgs = New-Object System.Collections.Generic.List[string]
        $curlArgs.Add("--fail")
        $curlArgs.Add("--location")
        $curlArgs.Add("--proto")
        $curlArgs.Add("=https")
        $curlArgs.Add("--proto-redir")
        $curlArgs.Add("=https")
        $curlArgs.Add("--connect-timeout")
        $curlArgs.Add("10")
        if ($MaxTimeSec -gt 0) {
            $curlArgs.Add("--max-time")
            $curlArgs.Add("$MaxTimeSec")
        }
        $curlArgs.Add("--speed-limit")
        $curlArgs.Add("$MinBytesPerSec")
        $curlArgs.Add("--speed-time")
        $curlArgs.Add("15")
        if ($Resume -and (Test-Path -LiteralPath $OutFile -PathType Leaf)) {
            $curlArgs.Add("--continue-at")
            $curlArgs.Add("-")
        }
        $curlArgs.Add("--progress-bar")
        $curlArgs.Add("--output")
        $curlArgs.Add($OutFile)
        $curlArgs.Add($Url)

        Invoke-Native $curlExe $curlArgs.ToArray()
        if ($script:LastNativeCode -eq 0 -and (Test-Path -LiteralPath $OutFile -PathType Leaf)) {
            return $true
        }
        Write-Warn "$Label failed or too slow (< $([Math]::Round($MinBytesPerSec / 1024)) KB/s, curl exit $($script:LastNativeCode)); switching to next source..."
        if (-not $Resume) {
            Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
        }
        return $false
    }

    $prevProgress = $ProgressPreference
    $ProgressPreference = "SilentlyContinue"
    try {
        Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing -TimeoutSec 30
        return (Test-Path -LiteralPath $OutFile -PathType Leaf)
    } catch {
        Write-Warn "$Label download failed: $($_.Exception.Message)"
        if (-not $Resume) {
            Remove-Item -LiteralPath $OutFile -Force -ErrorAction SilentlyContinue
        }
        return $false
    } finally {
        $ProgressPreference = $prevProgress
    }
}

function Fetch-HttpsText([string]$Url) {
    $curlExe = Find-SystemTool "curl.exe"
    if ($curlExe) {
        $res = Invoke-NativeCapture $curlExe @(
            "--fail", "--silent", "--location",
            "--proto", "=https", "--proto-redir", "=https",
            "--connect-timeout", "10", "--max-time", "20",
            $Url
        )
        if ($res.Code -eq 0 -and $res.Output) {
            return ($res.Output -join "`n")
        }
        return ""
    }
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 20
        return [string]$resp.Content
    } catch {
        return ""
    }
}

function Install-PortablePython313([string]$TargetDir, [string]$MirrorPref) {
    $tarExe = Find-SystemTool "tar.exe"
    if (-not $tarExe) {
        Write-Warn "System tar.exe not found; skipping portable standalone Python archive."
        return $null
    }

    $isArm64 = ($env:PROCESSOR_ARCHITECTURE -eq "ARM64")
    $releaseTag = "20261215"
    if ($isArm64) {
        $fileName = "cpython-3.13.18+20261215-aarch64-pc-windows-msvc-install_only_stripped.tar.gz"
        $expectedSha = "5c4f730b340221d5513ca9f6490d85e987b7ea295287534bd03a5b4712e0b6db"
    } else {
        $fileName = "cpython-3.13.18+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
        $expectedSha = "8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932"
    }
    $escFile = [uri]::EscapeDataString($fileName)

    $cnSources = @(
        @{ Name = "NJU China Mirror (portable Python 3.13.18)"; Url = "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/$releaseTag/$escFile" },
        @{ Name = "npmmirror China Mirror (portable Python 3.13.18)"; Url = "https://registry.npmmirror.com/-/binary/python-build-standalone/$releaseTag/$escFile" }
    )
    $officialSources = @(
        @{ Name = "Official GitHub Releases (portable Python 3.13.18)"; Url = "https://github.com/astral-sh/python-build-standalone/releases/download/$releaseTag/$escFile" }
    )
    $sources = if ($MirrorPref -eq "official") { $officialSources + $cnSources } else { $cnSources + $officialSources }

    Write-Step "Installing portable isolated Python 3.13.18 (zero Registry/MSI conflicts)"
    $archiveTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("freefall-py313-standalone-" + $PID + ".tar.gz")
    try {
        $verified = $false
        foreach ($src in $sources) {
            Write-Info "Downloading from $($src.Name)..."
            if (-not (Download-FileHttps -Url $src.Url -OutFile $archiveTmp -Label $src.Name)) {
                continue
            }
            $actualSha = (Get-FileHash -LiteralPath $archiveTmp -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actualSha -ne $expectedSha) {
                Write-Warn "$($src.Name) SHA-256 mismatch (got $actualSha); trying next source..."
                Remove-Item -LiteralPath $archiveTmp -Force -ErrorAction SilentlyContinue
                continue
            }
            Write-Info "Verified SHA-256 checksum ($expectedSha)."
            $verified = $true
            break
        }
        if (-not $verified) {
            return $null
        }

        if (Test-Path -LiteralPath $TargetDir) {
            Remove-Item -LiteralPath $TargetDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        New-Item -ItemType Directory -Force -Path $TargetDir | Out-Null
        Write-Info "Extracting portable Python 3.13.18 into $TargetDir..."
        Invoke-Native $tarExe @("-xzf", $archiveTmp, "-C", $TargetDir)
        if ($script:LastNativeCode -ne 0) {
            Write-Warn "tar.exe extraction failed (exit $($script:LastNativeCode))."
            return $null
        }
        $found = Find-BasePython "" $true $TargetDir $true
        if ($found) {
            Write-Info "Portable Python $($found.Version) ready ($($found.Exe))."
            return $found
        }
    } finally {
        Remove-Item -LiteralPath $archiveTmp -Force -ErrorAction SilentlyContinue
    }
    return $null
}

function New-VenvWithUv([string]$UvExe, [string]$TargetVenv, $LocalPy, [string]$MirrorPref) {
    if ($LocalPy) {
        Write-Info "Creating venv with uv using Python $($LocalPy.Version) ($($LocalPy.Exe))..."
        Invoke-Native $UvExe @("venv", "--seed", "--python", $LocalPy.Exe, $TargetVenv)
        if ($script:LastNativeCode -eq 0) {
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
            Invoke-Native $UvExe @("venv", "--seed", "--python", "3.13", $TargetVenv)
            if ($script:LastNativeCode -eq 0 -and (Test-Path -LiteralPath (Join-Path $TargetVenv "Scripts\python.exe") -PathType Leaf)) {
                Write-Info "Python 3.13 venv ready via $($m.Name)."
                return $true
            }
            Write-Warn "$($m.Name) failed (exit $($script:LastNativeCode)); trying next source..."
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

function Install-ManagedPython313([string]$TargetDir, [string]$Version, [string]$MirrorPref, [string]$ExplicitInstaller, [bool]$SkipLocalScan = $false, [bool]$LocalExeAlreadyTried = $false) {
    $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }

    # 1. Reuse a pre-downloaded local installer if not already checked (0 bytes downloaded).
    if (-not $SkipLocalScan) {
        $localExe = Find-LocalPythonInstaller -ExplicitPath $ExplicitInstaller -Arch $arch
        if ($localExe) {
            $LocalExeAlreadyTried = $true
            $installed = Install-PythonFromExe -InstallerPath $localExe -TargetDir $TargetDir
            if ($installed) {
                return $installed
            }
        }
    }

    # 2. Portable SHA-256-verified standalone CPython 3.13 archive (bypasses all MSI/WiX/Registry conflicts).
    $portable = Install-PortablePython313 -TargetDir $TargetDir -MirrorPref $MirrorPref
    if ($portable) {
        return $portable
    }

    # 3. Fallback: download verified PSF-signed .exe installer (skip if an identical local .exe already failed).
    if (-not $LocalExeAlreadyTried) {
        Write-Step "Fallback: downloading official PSF Python 3.13 Windows installer"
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
    }

    # 4. Final fallback: winget per-user Python 3.13 install.
    $winget = Get-Command "winget.exe" -ErrorAction SilentlyContinue
    if ($winget) {
        Write-Info "Trying winget to install Python 3.13 for current user..."
        Invoke-Native $winget.Source @(
            "install", "-e", "--id", "Python.Python.3.13",
            "--scope", "user", "--silent",
            "--accept-package-agreements", "--accept-source-agreements"
        )
        if ($script:LastNativeCode -eq 0) {
            $found = Find-BasePython "" $true $TargetDir $true
            if ($found) {
                Write-Info "Python $($found.Version) installed via winget ($($found.Exe))."
                return $found
            }
        } else {
            Write-Warn "winget install exited with code $($script:LastNativeCode)."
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
    $isBlackwell = ($gpuName -match "RTX\s*50\d\d" -or $gpuName -match "Blackwell")
    $cudaMatch = [regex]::Match($summary, "CUDA Version:\s*(\d+)\.(\d+)")
    if ($cudaMatch.Success) {
        $major = [int]$cudaMatch.Groups[1].Value
        $minor = [int]$cudaMatch.Groups[2].Value
        if ($isBlackwell -or $major -gt 12 -or ($major -eq 12 -and $minor -ge 8)) {
            return @{ Tag = "cu128"; Label = "CUDA 12.8 ($gpuName, ${vramMb} MB VRAM, driver CUDA $major.$minor)" }
        }
        if ($major -eq 12 -and $minor -ge 4) {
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
    if ($isBlackwell) {
        return @{ Tag = "cu128"; Label = "CUDA 12.8 ($gpuName)" }
    }
    return @{ Tag = "cu124"; Label = "CUDA 12.4 ($gpuName)" }
}

function Build-TorchSources([string]$Tag, [string]$MirrorPref) {
    # NEVER mix a PyPI --extra-index-url into torch installation: PyPI carries newer
    # CPU-only torch version numbers (e.g. 2.16.0 > 2.9.1+cu128), which causes pip to
    # shadow CUDA wheels or hit 403 on mirrors that block PyPI torch binaries.
    $njuSource = @{
        Name = "NJU China Mirror ($Tag)"
        IsMirror = $true
        IndexUrl = "https://mirror.nju.edu.cn/pytorch/whl/$Tag"
        WheelPageUrl = "https://mirror.nju.edu.cn/pytorch/whl/$Tag/torch/"
        ExtraIndexUrl = ""
        FindLinksUrl = ""
        NoIndex = $false
    }
    $officialSource = @{
        Name = "Official PyTorch ($Tag)"
        IsMirror = $false
        IndexUrl = "https://download.pytorch.org/whl/$Tag"
        WheelPageUrl = "https://download.pytorch.org/whl/$Tag/torch/"
        ExtraIndexUrl = ""
        FindLinksUrl = ""
        NoIndex = $false
    }
    $aliyunSource = @{
        Name = "Aliyun China Mirror ($Tag)"
        IsMirror = $true
        IndexUrl = ""
        WheelPageUrl = "https://mirrors.aliyun.com/pytorch-wheels/$Tag/"
        ExtraIndexUrl = ""
        FindLinksUrl = "https://mirrors.aliyun.com/pytorch-wheels/$Tag/"
        NoIndex = $true
    }
    if ($MirrorPref -eq "official") {
        return @($officialSource, $njuSource, $aliyunSource)
    }
    # Empirical China speed order: NJU (multi-MB/s) -> Official PyTorch -> Aliyun (throttled fallback).
    return @($njuSource, $officialSource, $aliyunSource)
}

function Resolve-BestTorchWheel([string]$PageUrl, [string]$Tag, [string]$PyTag, [string]$PlatTag) {
    $html = Fetch-HttpsText $PageUrl
    if (-not $html) { return $null }
    $escTag = [regex]::Escape($Tag)
    $escPy = [regex]::Escape($PyTag)
    $escPlat = [regex]::Escape($PlatTag)
    $pat = 'href="([^"]*torch-([0-9]+\.[0-9]+\.[0-9]+)(?:%2B|&#43;|\+)' + $escTag + '-' + $escPy + '-' + $escPy + '-' + $escPlat + '\.whl(?:#sha256=([0-9a-fA-F]{64}))?)"'
    $ms = [regex]::Matches($html, $pat, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
    if ($ms.Count -eq 0) { return $null }

    $best = $null
    foreach ($m in $ms) {
        try {
            $ver = [Version]$m.Groups[2].Value
        } catch {
            continue
        }
        $rawHref = $m.Groups[1].Value -replace '&#43;', '%2B'
        $sha = if ($m.Groups[3].Success) { $m.Groups[3].Value.ToLowerInvariant() } else { "" }
        $hrefNoFrag = $rawHref.Split("#")[0]
        $url = ([System.Uri]::new([System.Uri]$PageUrl, $hrefNoFrag)).AbsoluteUri
        $fileName = [System.Uri]::UnescapeDataString(($hrefNoFrag.Split("/") | Select-Object -Last 1))
        if (-not $best -or $ver -gt $best.Version) {
            $best = @{ Version = $ver; Url = $url; FileName = $fileName; Sha256 = $sha }
        }
    }
    return $best
}

function Install-TorchDirectWithResume {
    param(
        [string]$UvExe,
        [string]$VenvPython,
        [string]$Tag,
        [array]$Sources
    )
    $abiRes = Invoke-NativeCapture $VenvPython @("-c", "import sys, platform; m = platform.machine().lower(); p = 'win_arm64' if 'arm' in m else 'win_amd64'; print(f'cp{sys.version_info[0]}{sys.version_info[1]}|{p}')")
    if ($abiRes.Code -ne 0 -or -not $abiRes.Output) {
        return $null
    }
    $abiParts = ($abiRes.Output | Select-Object -Last 1).ToString().Trim().Split("|", 2)
    if ($abiParts.Count -ne 2) { return $null }
    $pyTag = $abiParts[0]
    $platTag = $abiParts[1]

    $dlDir = Join-Path (Resolve-FreefallHome) "downloads"
    New-Item -ItemType Directory -Force -Path $dlDir | Out-Null

    foreach ($src in $Sources) {
        if (-not $src.WheelPageUrl) { continue }
        Write-Info "Checking $($src.Name) for torch ($Tag, $pyTag-$platTag)..."
        $pick = Resolve-BestTorchWheel -PageUrl $src.WheelPageUrl -Tag $Tag -PyTag $pyTag -PlatTag $platTag
        if (-not $pick) {
            Write-Warn "$($src.Name) has no matching $pyTag-$platTag $Tag wheel; trying next source..."
            continue
        }
        $localWhl = Join-Path $dlDir $pick.FileName
        $needDownload = $true
        if ((Test-Path -LiteralPath $localWhl -PathType Leaf) -and $pick.Sha256) {
            $existingSha = (Get-FileHash -LiteralPath $localWhl -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($existingSha -eq $pick.Sha256) {
                Write-Info "Reusing verified cached wheel: $($pick.FileName)"
                $needDownload = $false
            }
        }
        if ($needDownload) {
            $canResume = [bool]$pick.Sha256
            Write-Info "Downloading $($pick.FileName) from $($src.Name) (resumable=$canResume, auto-switch if < 100 KB/s)..."
            $ok = Download-FileHttps -Url $pick.Url -OutFile $localWhl -Label $src.Name -MinBytesPerSec 102400 -MaxTimeSec 0 -Resume:$canResume
            if (-not $ok) {
                continue
            }
            if ($pick.Sha256) {
                Write-Info "Verifying SHA-256 checksum for $($pick.FileName)..."
                $actualSha = (Get-FileHash -LiteralPath $localWhl -Algorithm SHA256).Hash.ToLowerInvariant()
                if ($actualSha -ne $pick.Sha256) {
                    Write-Warn "Cached/partial wheel SHA-256 mismatch; removing corrupt file and retrying once cleanly..."
                    Remove-Item -LiteralPath $localWhl -Force -ErrorAction SilentlyContinue
                    $ok2 = Download-FileHttps -Url $pick.Url -OutFile $localWhl -Label $src.Name -MinBytesPerSec 102400 -MaxTimeSec 0
                    if (-not $ok2) { continue }
                    $actualSha = (Get-FileHash -LiteralPath $localWhl -Algorithm SHA256).Hash.ToLowerInvariant()
                    if ($actualSha -ne $pick.Sha256) {
                        Write-Warn "$($src.Name) wheel SHA-256 verification failed; trying next source..."
                        Remove-Item -LiteralPath $localWhl -Force -ErrorAction SilentlyContinue
                        continue
                    }
                }
                Write-Info "Verified wheel SHA-256."
            }
        }

        Write-Info "Installing local wheel $($pick.FileName) (--no-deps)..."
        if ($UvExe) {
            Invoke-Native $UvExe @("pip", "install", "--python", $VenvPython, "--no-deps", $localWhl)
        } else {
            Invoke-Native $VenvPython @("-m", "pip", "install", "--disable-pip-version-check", "--no-deps", $localWhl)
        }
        if ($script:LastNativeCode -eq 0) {
            # Remove the multi-GB wheel archive once unpacked into site-packages.
            Remove-Item -LiteralPath $localWhl -Force -ErrorAction SilentlyContinue
            Write-Info "Installed torch $($pick.Version)+$Tag via $($src.Name)."
            return $src
        }
        Write-Warn "Local wheel install failed (exit $($script:LastNativeCode)); trying next source..."
    }
    return $null
}

function Invoke-PackageInstall {
    param(
        [string]$UvExe,
        [string]$VenvPython,
        [string[]]$Packages = @(),
        [array]$Sources,
        [string]$ConstraintFile = "",
        [string]$RequirementsFile = "",
        [switch]$NoDeps,
        [switch]$UnsafeBestMatch
    )
    foreach ($src in $Sources) {
        $srcLabel = if ($src.FindLinksUrl -and $src.IndexUrl) {
            "$($src.FindLinksUrl) + $($src.IndexUrl)"
        } elseif ($src.FindLinksUrl) {
            $src.FindLinksUrl
        } else {
            $src.IndexUrl
        }
        Write-Info "Trying $($src.Name): $srcLabel"
        $argsList = New-Object System.Collections.Generic.List[string]
        if ($UvExe) {
            $argsList.Add("pip")
            $argsList.Add("install")
            $argsList.Add("--python")
            $argsList.Add($VenvPython)
            if ($NoDeps) { $argsList.Add("--no-deps") }
            if ($src.NoIndex) {
                $argsList.Add("--no-index")
            } elseif ($src.IndexUrl) {
                $argsList.Add("--index-url")
                $argsList.Add($src.IndexUrl)
            }
            if ($src.ExtraIndexUrl) {
                $argsList.Add("--extra-index-url")
                $argsList.Add($src.ExtraIndexUrl)
            }
            if ($src.FindLinksUrl) {
                $argsList.Add("--find-links")
                $argsList.Add($src.FindLinksUrl)
            }
            if ($UnsafeBestMatch) {
                $argsList.Add("--index-strategy")
                $argsList.Add("unsafe-best-match")
            }
            if ($ConstraintFile) {
                $argsList.Add("-c")
                $argsList.Add($ConstraintFile)
            }
            if ($RequirementsFile) {
                $argsList.Add("-r")
                $argsList.Add($RequirementsFile)
            }
            foreach ($pkg in $Packages) { $argsList.Add($pkg) }
            $env:UV_HTTP_TIMEOUT = "20"
            Invoke-Native $UvExe $argsList.ToArray()
        } else {
            $argsList.Add("-m")
            $argsList.Add("pip")
            $argsList.Add("install")
            $argsList.Add("--disable-pip-version-check")
            $argsList.Add("--prefer-binary")
            $argsList.Add("--progress-bar")
            $argsList.Add("on")
            $argsList.Add("--retries")
            $argsList.Add("1")
            $argsList.Add("--timeout")
            $argsList.Add("20")
            $argsList.Add("--upgrade-strategy")
            $argsList.Add("only-if-needed")
            if ($NoDeps) { $argsList.Add("--no-deps") }
            if ($src.NoIndex) {
                $argsList.Add("--no-index")
            } elseif ($src.IndexUrl) {
                $argsList.Add("--index-url")
                $argsList.Add($src.IndexUrl)
            }
            if ($src.ExtraIndexUrl) {
                $argsList.Add("--extra-index-url")
                $argsList.Add($src.ExtraIndexUrl)
            }
            if ($src.FindLinksUrl) {
                $argsList.Add("--find-links")
                $argsList.Add($src.FindLinksUrl)
            }
            if ($ConstraintFile) {
                $argsList.Add("-c")
                $argsList.Add($ConstraintFile)
            }
            if ($RequirementsFile) {
                $argsList.Add("-r")
                $argsList.Add($RequirementsFile)
            }
            foreach ($pkg in $Packages) { $argsList.Add($pkg) }
            Invoke-Native $VenvPython $argsList.ToArray()
        }
        if ($script:LastNativeCode -eq 0) {
            Write-Info "Succeeded via $($src.Name)."
            return $src
        }
        Write-Warn "$($src.Name) failed (exit $($script:LastNativeCode)); trying next mirror..."
    }
    return $null
}

function Get-TorchRuntimeDeps([string]$VenvPython) {
    $depCode = "import importlib.metadata as m; reqs = m.requires('torch') or []; print('\n'.join(r for r in reqs if 'extra' not in (r.split(';', 1)[1] if ';' in r else '')))"
    $res = Invoke-NativeCapture $VenvPython @("-c", $depCode)
    $out = New-Object System.Collections.Generic.List[string]
    if ($res.Code -eq 0 -and $res.Output) {
        foreach ($ln in $res.Output) {
            $t = if ($ln) { $ln.ToString().Trim() } else { "" }
            if ($t) { $out.Add($t) }
        }
    }
    if ($out.Count -eq 0) {
        foreach ($fallback in @("filelock", "typing-extensions", "sympy", "networkx", "jinja2", "fsspec", "setuptools")) {
            $out.Add($fallback)
        }
    }
    return $out.ToArray()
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
$reqTmp = $null
$verifyTmp = $null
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
        $existingVenvInfo = Test-PythonCandidate $venvPy $false $false
        if (-not $existingVenvInfo) {
            Write-Warn "Existing incomplete venv uses an incompatible Python version; recreating with Python 3.13..."
            Remove-Item -LiteralPath $VenvDir -Recurse -Force
        }
    }
    if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
        $needEnsurePip = -not [bool]$uvExe
        $basePy = Find-BasePython $BasePython $needEnsurePip $managedPyDir $true
        $localExeTried = $false

        # If no compatible Python is installed yet, reuse any local pre-downloaded Python 3.13 installer first.
        if (-not $basePy) {
            $localExe = Find-LocalPythonInstaller -ExplicitPath $PythonInstaller -Arch $arch
            if ($localExe) {
                $localExeTried = $true
                $basePy = Install-PythonFromExe -InstallerPath $localExe -TargetDir $managedPyDir
            }
        }

        $created = $false
        if ($uvExe) {
            $created = New-VenvWithUv -UvExe $uvExe -TargetVenv $VenvDir -LocalPy $basePy -MirrorPref $MirrorPreference
        }
        if (-not $created) {
            if (-not $basePy) {
                $basePy = Find-BasePython $BasePython $true $managedPyDir $false
            }
            if (-not $basePy) {
                $basePy = Install-ManagedPython313 -TargetDir $managedPyDir -Version $PythonVersion -MirrorPref $MirrorPreference -ExplicitInstaller $PythonInstaller -SkipLocalScan $true -LocalExeAlreadyTried $localExeTried
            }
            if (-not $basePy) {
                throw "Could not automatically download or install Python 3.13. Check your network connection or pass -BasePython <path-to-python313.exe>."
            }
            Write-Info "Creating venv with Python $($basePy.Version) ($($basePy.Exe))..."
            if ($uvExe) {
                Invoke-Native $uvExe @("venv", "--seed", "--python", $basePy.Exe, $VenvDir)
            } else {
                Invoke-Native $basePy.Exe @("-m", "venv", $VenvDir)
            }
            if ($script:LastNativeCode -ne 0) {
                throw "Failed to create Python virtual environment at $VenvDir (exit $($script:LastNativeCode))"
            }
        }
    }
    if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
        throw "Virtual environment python not found at $venvPy"
    }

    $tag = $flavor.Tag
    $existingTorchRes = Invoke-NativeCapture $venvPy @("-c", "import importlib.metadata as m; print(m.version('torch'))")
    $existingTorch = if ($existingTorchRes.Code -eq 0 -and $existingTorchRes.Output) {
        ($existingTorchRes.Output | Select-Object -Last 1).ToString().Trim()
    } else { "" }

    $winningTorch = $null
    if ($existingTorch -and (($tag -eq "cpu") -or ($existingTorch -like "*+$tag"))) {
        Write-Step "Reusing already-installed PyTorch ($existingTorch)"
        $winningTorch = @{ Name = "Existing venv"; IsMirror = ($MirrorPreference -eq "china") }
    } else {
        $torchSources = Build-TorchSources -Tag $tag -MirrorPref $MirrorPreference
        $orderHint = if ($MirrorPreference -eq "official") { "official first, China mirror fallback" } else { "NJU China mirror first, official/Aliyun fallback" }
        Write-Step "Installing PyTorch ($tag): $orderHint"

        $winningTorch = Install-TorchDirectWithResume -UvExe $uvExe -VenvPython $venvPy -Tag $tag -Sources $torchSources
        if (-not $winningTorch) {
            $winningTorch = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Packages @("torch") -Sources $torchSources -NoDeps
        }
        if (-not $winningTorch -and $tag -eq "cu128") {
            Write-Warn "CUDA 12.8 PyTorch failed on all sources; retrying with CUDA 12.4..."
            $cu124Sources = Build-TorchSources -Tag "cu124" -MirrorPref $MirrorPreference
            $winningTorch = Install-TorchDirectWithResume -UvExe $uvExe -VenvPython $venvPy -Tag "cu124" -Sources $cu124Sources
            if (-not $winningTorch) {
                $winningTorch = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Packages @("torch") -Sources $cu124Sources -NoDeps
            }
        }
        if (-not $winningTorch -and $tag -ne "cpu") {
            Write-Warn "CUDA PyTorch ($tag) failed on all sources; retrying with CPU PyTorch..."
            $cpuSources = Build-TorchSources -Tag "cpu" -MirrorPref $MirrorPreference
            $winningTorch = Install-TorchDirectWithResume -UvExe $uvExe -VenvPython $venvPy -Tag "cpu" -Sources $cpuSources
            if (-not $winningTorch) {
                $winningTorch = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Packages @("torch") -Sources $cpuSources -NoDeps
            }
        }
        if (-not $winningTorch) {
            throw "Could not install PyTorch from China mirrors or official sources. Check your network and try again."
        }
    }

    # Pin the installed torch version (preserving +cu128/+cu124/+cpu) via metadata so PyPI
    # never overwrites CUDA torch with a CPU wheel while installing torch deps & qwen-asr.
    $verRes = Invoke-NativeCapture $venvPy @("-c", "import importlib.metadata as m; print(m.version('torch'))")
    if ($verRes.Code -ne 0 -or -not $verRes.Output) {
        throw "PyTorch installed but failed to report its version."
    }
    $installedTorch = ($verRes.Output | Select-Object -Last 1).ToString().Trim()
    Write-Info "Pinned torch==$installedTorch"
    $constraintTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("freefall-torch-pin-" + $PID + ".txt")
    Set-Content -LiteralPath $constraintTmp -Value "torch==$installedTorch" -Encoding Ascii

    $torchDeps = Get-TorchRuntimeDeps -VenvPython $venvPy
    $pkgList = New-Object System.Collections.Generic.List[string]
    foreach ($d in $torchDeps) { $pkgList.Add($d) }
    $pkgList.Add("qwen-asr")
    $reqTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("freefall-qwen-reqs-" + $PID + ".txt")
    Set-Content -LiteralPath $reqTmp -Value $pkgList.ToArray() -Encoding Ascii

    if ($MirrorPreference -eq "china" -or $winningTorch.IsMirror) {
        # Empirical China PyPI order: Huawei Cloud (~50 MB/s) -> NJU (~3 MB/s) -> USTC -> TUNA -> Official -> Aliyun.
        $pypiSources = @(
            @{ Name = "Huawei Cloud PyPI China Mirror"; IndexUrl = "https://repo.huaweicloud.com/repository/pypi/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "NJU PyPI China Mirror"; IndexUrl = "https://mirror.nju.edu.cn/pypi/web/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "USTC PyPI China Mirror"; IndexUrl = "https://pypi.mirrors.ustc.edu.cn/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "Tsinghua TUNA China Mirror"; IndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "Official PyPI"; IndexUrl = "https://pypi.org/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "Aliyun PyPI China Mirror"; IndexUrl = "https://mirrors.aliyun.com/pypi/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false }
        )
    } else {
        $pypiSources = @(
            @{ Name = "Official PyPI"; IndexUrl = "https://pypi.org/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "Huawei Cloud PyPI China Mirror"; IndexUrl = "https://repo.huaweicloud.com/repository/pypi/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "NJU PyPI China Mirror"; IndexUrl = "https://mirror.nju.edu.cn/pypi/web/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "Tsinghua TUNA China Mirror"; IndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false },
            @{ Name = "Aliyun PyPI China Mirror"; IndexUrl = "https://mirrors.aliyun.com/pypi/simple"; ExtraIndexUrl = ""; FindLinksUrl = ""; NoIndex = $false }
        )
    }

    Write-Step "Installing qwen-asr and runtime dependencies (preserving torch==$installedTorch)"
    $winningQwen = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Sources $pypiSources -ConstraintFile $constraintTmp -RequirementsFile $reqTmp
    if (-not $winningQwen) {
        throw "Could not install qwen-asr from China mirrors or official PyPI. Check your network and try again."
    }

    Write-Step "Verifying Qwen3-ASR runtime"
    $verifyTmp = Join-Path ([System.IO.Path]::GetTempPath()) ("freefall-qwen-verify-" + $PID + ".py")
    @'
import torch, qwen_asr
ok_cuda = False
if torch.cuda.is_available():
    try:
        _ = (torch.zeros(1, device="cuda") + 1).item()
        ok_cuda = True
    except Exception as e:
        print(f"CUDA_WARN: {e}")
print(f"torch={torch.__version__} cuda={ok_cuda}")
'@ | Set-Content -LiteralPath $verifyTmp -Encoding Ascii
    $verifyRes = Invoke-NativeCapture $venvPy @($verifyTmp)
    if ($verifyRes.Code -ne 0 -or -not $verifyRes.Output) {
        throw "Verification failed when importing torch and qwen_asr."
    }
    foreach ($line in $verifyRes.Output) {
        if ($line -and $line.ToString().StartsWith("CUDA_WARN:")) {
            Write-Warn $line.ToString()
        }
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
    if ($reqTmp) {
        Remove-Item -LiteralPath $reqTmp -Force -ErrorAction SilentlyContinue
    }
    if ($verifyTmp) {
        Remove-Item -LiteralPath $verifyTmp -Force -ErrorAction SilentlyContinue
    }
}
