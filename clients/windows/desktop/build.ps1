# Build a self-contained .NET desktop client. Optionally include the brain
# from a clean Freefall MSI staging directory for a portable Windows build.
param([string]$BrainDirectory, [switch]$Test)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = (Resolve-Path "$PSScriptRoot\..\..\..").Path
$project = Join-Path $PSScriptRoot Freefall.csproj
$out = Join-Path $root dist\Freefall-Windows
$stage = Join-Path $root ("build\desktop-" + [guid]::NewGuid().ToString('N'))
$flags = $env:RUSTFLAGS
try {
    $cargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { "$HOME\.cargo" }
    $env:RUSTFLAGS = "-C target-feature=+crt-static --remap-path-prefix=$root=freefall --remap-path-prefix=$cargoHome=cargo"
    cargo build --manifest-path "$root\clients\Cargo.toml" --release --locked -p freefall-windows --bin freefall-desktop-host
    if ($LASTEXITCODE) { throw 'Could not build the Windows host' }
} finally {
    $env:RUSTFLAGS = $flags
}
$props = @('-r','win-x64','-p:SelfContained=true','-p:PublishSingleFile=true','-p:EnableSingleFileAnalyzer=false')
dotnet restore $project --locked-mode @props
if ($LASTEXITCODE) { throw 'Could not restore desktop dependencies' }
dotnet publish $project --no-restore -c Release -o $stage @props -p:IncludeNativeLibrariesForSelfExtract=true -p:EnableCompressionInSingleFile=true -p:DebugType=None -p:DebugSymbols=false
if ($LASTEXITCODE) { throw 'Could not publish the desktop app' }
Copy-Item -LiteralPath "$root\clients\target\release\freefall-desktop-host.exe" -Destination $stage
Copy-Item -LiteralPath "$root\LICENSE" -Destination "$stage\LICENSE.txt"
Copy-Item -LiteralPath "$PSScriptRoot\README.md" -Destination $stage
$license = Get-Content -LiteralPath "$root\LICENSE" -Raw
$license.Replace('2026 Freefall contributors','2023 Mark Heath (NAudio.Core and NAudio.WinMM 2.2.1)') |
    Set-Content -Encoding UTF8 -LiteralPath "$stage\NAudio-LICENSE.txt"
$assets = Get-Content -LiteralPath "$PSScriptRoot\obj\project.assets.json" -Raw | ConvertFrom-Json
$packages = $assets.project.restore.packagesPath
foreach ($dep in $assets.project.frameworks.PSObject.Properties.Value.downloadDependencies) {
    if ($dep.name -notin 'Microsoft.NETCore.App.Runtime.win-x64','Microsoft.WindowsDesktop.App.Runtime.win-x64') { continue }
    $version = $dep.version.TrimStart('[').Split(',')[0]
    $runtime = Join-Path $packages "$($dep.name)\$version"
    Get-ChildItem -LiteralPath $runtime -File | Where-Object { $_.Name -match '^(LICENSE|THIRD-PARTY-NOTICES)' } |
        ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination "$stage\$($dep.name)-$($_.Name)" }
}
if ($BrainDirectory) {
    if (!(Test-Path -LiteralPath "$BrainDirectory\python\python.exe" -PathType Leaf)) { throw 'Expected the staged brain folder' }
    Copy-Item -LiteralPath $BrainDirectory -Destination "$stage\brain" -Recurse
    # A v0.3.0 MSI may predate native Codex trust checks. Use the provider
    # from this checkout and replace the MSI's unchecked-hash bytecode too.
    $python = "$stage\brain\python"
    $providers = "$python\Lib\site-packages\freefall\providers"
    foreach ($module in 'chatgpt.py','windows_codex.py') {
        Copy-Item -LiteralPath "$root\src\freefall\providers\$module" -Destination $providers -Force
        & "$python\python.exe" -I -B -m compileall -f -q --invalidation-mode unchecked-hash -s $python -p 'brain\python' "$providers\$module"
        if ($LASTEXITCODE) { throw "Could not compile $module" }
    }
}
if ($Test) {
    $report = Join-Path $stage 'smoke'
    $process = Start-Process -FilePath "$stage\Freefall.exe" -WindowStyle Hidden -ArgumentList '--smoke-test' -PassThru
    if (!$process.WaitForExit(90000)) { $process.Kill(); throw 'Desktop smoke test timed out' }
    if ($process.ExitCode -ne 0 -or !(Test-Path -LiteralPath "$report\smoke.txt") -or
        !(Get-Content "$report\smoke.txt" -Raw).StartsWith('PASS ')) { throw "Desktop smoke test failed. See $report" }
    Move-Item -LiteralPath $report -Destination "$stage-smoke"
    Write-Host "Desktop smoke test passed. Screens and report in $stage-smoke"
}
# Package only the fresh publish directory. Keep the extracted app easy to launch.
New-Item -ItemType Directory -Force -Path "$root\dist" | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem
[IO.Compression.ZipFile]::CreateFromDirectory($stage, "$stage.zip")
Move-Item -LiteralPath "$stage.zip" -Destination "$out.zip" -Force
if (Test-Path -LiteralPath $out) {
    Write-Host "Existing extracted folder preserved. New build in $stage"
} else {
    Move-Item -LiteralPath $stage -Destination $out
}
Get-FileHash -LiteralPath "$out.zip" -Algorithm SHA256
