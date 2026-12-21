<#
.SYNOPSIS
  Automatically set up an isolated Python runtime (~/.freefall/qwen-asr-venv)
  with PyTorch and qwen-asr for Freefall's local Qwen3-ASR speech models.

.DESCRIPTION
  - Never modifies Freefall's own brain .venv or MSI Python runtime.
  - Auto-detects NVIDIA GPU + CUDA driver via nvidia-smi (falls back to CPU).
  - Tries official PyTorch / PyPI indexes first, then automatically falls back
    to China mirrors (Aliyun / SJTU / Tsinghua TUNA) on timeout or failure.
  - Verifies `import torch, qwen_asr` before writing `.freefall-qwen-asr-ready`.
#>
[CmdletBinding()]
param(
    [string]$VenvDir = "",
    [string]$BasePython = "",
    [ValidateSet("auto", "cuda", "cpu")]
    [string]$Device = "auto",
    [switch]$Force,
    [switch]$NonInteractive
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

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

function Resolve-DefaultVenvDir {
    if ($env:FREEFALL_MODELS_DIR -and $env:FREEFALL_MODELS_DIR.Trim()) {
        $modelsParent = Split-Path -Parent $env:FREEFALL_MODELS_DIR.Trim()
        if ($modelsParent) {
            return (Join-Path $modelsParent "qwen-asr-venv")
        }
    }
    $homeDir = $env:USERPROFILE
    if (-not $homeDir) { $homeDir = $HOME }
    return (Join-Path (Join-Path $homeDir ".freefall") "qwen-asr-venv")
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

function Find-BasePython([string]$ExplicitPython, [bool]$RequireEnsurePip) {
    $candidates = New-Object System.Collections.Generic.List[string]

    if ($ExplicitPython -and $ExplicitPython.Trim()) {
        $candidates.Add($ExplicitPython.Trim())
    }

    # 1. Freefall repo or MSI bundled Python relative to script location.
    if ($PSScriptRoot) {
        $repoRoot = Split-Path -Parent $PSScriptRoot
        if ($repoRoot) {
            $candidates.Add((Join-Path $repoRoot ".venv\Scripts\python.exe"))
            $candidates.Add((Join-Path $repoRoot "brain\python\python.exe"))
        }
    }

    # 2. Windows py launcher (prefer 3.12 then 3.13 then 3.11).
    $pyLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($tag in @("-3.12", "-3.13", "-3.11", "-3.10")) {
            $res = Invoke-NativeCapture $pyLauncher.Source @($tag, "-c", "import sys; print(sys.executable)")
            if ($res.Code -eq 0 -and $res.Output) {
                $p = ($res.Output | Select-Object -Last 1).ToString().Trim()
                if ($p) { $candidates.Add($p) }
            }
        }
    }

    # 3. python / python3 on PATH and standard per-user install locations.
    foreach ($name in @("python.exe", "python3.exe")) {
        $cmds = Get-Command $name -All -ErrorAction SilentlyContinue
        foreach ($c in $cmds) {
            if ($c.Source) { $candidates.Add($c.Source) }
        }
    }
    if ($env:LOCALAPPDATA) {
        foreach ($sub in @("Programs\Python\Python312\python.exe", "Programs\Python\Python313\python.exe", "Programs\Python\Python311\python.exe")) {
            $candidates.Add((Join-Path $env:LOCALAPPDATA $sub))
        }
    }

    $seen = New-Object "System.Collections.Generic.HashSet[string]" ([System.StringComparer]::OrdinalIgnoreCase)
    foreach ($cand in $candidates) {
        if (-not $cand -or -not $seen.Add($cand)) { continue }
        $info = Test-PythonCandidate $cand $RequireEnsurePip
        if ($info) { return $info }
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
            $env:UV_HTTP_TIMEOUT = "30"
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

    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  Freefall Qwen3-ASR Local Runtime Auto-Setup" -ForegroundColor Cyan
    Write-Host "  Target: $VenvDir" -ForegroundColor Cyan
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
    $uvCmd = Get-Command "uv.exe" -ErrorAction SilentlyContinue
    $uvExe = if ($uvCmd) { $uvCmd.Source } else { "" }
    if ($uvExe) {
        Write-Info "Installer: uv ($uvExe)"
    } else {
        Write-Info "Installer: pip (python -m pip)"
    }

    Write-Step "Preparing isolated Python environment"
    $parentDir = Split-Path -Parent $VenvDir
    if ($parentDir) {
        New-Item -ItemType Directory -Force -Path $parentDir | Out-Null
    }
    if ($Force -and (Test-Path -LiteralPath $VenvDir)) {
        Write-Info "Removing existing environment (-Force)..."
        Remove-Item -LiteralPath $VenvDir -Recurse -Force
    }
    if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
        if ($uvExe) {
            Write-Info "Creating venv with uv (Python 3.12/3.13)..."
            $created = $false
            $basePy = Find-BasePython $BasePython $false
            if ($basePy) {
                $created = ((Invoke-Native $uvExe @("venv", "--seed", "--python", $basePy.Exe, $VenvDir)) -eq 0)
            }
            if (-not $created) {
                $created = ((Invoke-Native $uvExe @("venv", "--seed", "--python", "3.12", $VenvDir)) -eq 0)
            }
            if (-not $created) {
                throw "uv venv failed to create $VenvDir"
            }
        } else {
            $basePy = Find-BasePython $BasePython $true
            if (-not $basePy) {
                throw "No supported Python (3.10-3.13 with venv and pip) found. Install Python 3.12 or uv, then run setup again."
            }
            Write-Info "Using Python $($basePy.Version) ($($basePy.Exe))"
            $rc = Invoke-Native $basePy.Exe @("-m", "venv", $VenvDir)
            if ($rc -ne 0) {
                throw "Failed to create Python virtual environment at $VenvDir (exit $rc)"
            }
        }
    }
    if (-not (Test-Path -LiteralPath $venvPy -PathType Leaf)) {
        throw "Virtual environment python not found at $venvPy"
    }

    $tag = $flavor.Tag
    $torchSources = @(
        @{
            Name = "Official PyTorch ($tag)"
            IsMirror = $false
            IndexUrl = "https://download.pytorch.org/whl/$tag"
            ExtraIndexUrl = "https://pypi.org/simple"
        },
        @{
            Name = "Aliyun China Mirror ($tag)"
            IsMirror = $true
            IndexUrl = "https://mirrors.aliyun.com/pytorch-wheels/$tag"
            ExtraIndexUrl = "https://mirrors.aliyun.com/pypi/simple"
        },
        @{
            Name = "SJTU + Tsinghua TUNA China Mirror ($tag)"
            IsMirror = $true
            IndexUrl = "https://mirror.sjtu.edu.cn/pytorch-wheels/$tag"
            ExtraIndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple"
        }
    )

    Write-Step "Installing PyTorch ($tag): official source first, China mirror fallback"
    $winningTorch = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Packages @("torch") -Sources $torchSources
    if (-not $winningTorch -and $tag -ne "cpu") {
        Write-Warn "CUDA PyTorch ($tag) failed on all sources; retrying with CPU PyTorch..."
        $cpuSources = @(
            @{ Name = "Official PyTorch (cpu)"; IsMirror = $false; IndexUrl = "https://download.pytorch.org/whl/cpu"; ExtraIndexUrl = "https://pypi.org/simple" },
            @{ Name = "Aliyun China Mirror (cpu)"; IsMirror = $true; IndexUrl = "https://mirrors.aliyun.com/pytorch-wheels/cpu"; ExtraIndexUrl = "https://mirrors.aliyun.com/pypi/simple" },
            @{ Name = "SJTU + Tsinghua TUNA China Mirror (cpu)"; IsMirror = $true; IndexUrl = "https://mirror.sjtu.edu.cn/pytorch-wheels/cpu"; ExtraIndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple" }
        )
        $winningTorch = Invoke-PackageInstall -UvExe $uvExe -VenvPython $venvPy -Packages @("torch") -Sources $cpuSources
    }
    if (-not $winningTorch) {
        throw "Could not install PyTorch from official or China mirror sources. Check your network and try again."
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
    if ($winningTorch.IsMirror) {
        # Official PyTorch was unreachable/failed; prefer China PyPI mirrors first.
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
        throw "Could not install qwen-asr from official PyPI or China mirrors. Check your network and try again."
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
