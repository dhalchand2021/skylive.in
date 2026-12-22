$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
function Invoke-FreefallStep([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed with exit $LASTEXITCODE" }
}
Invoke-FreefallStep "cargo" @("test","--locked","--manifest-path","../clients/Cargo.toml","-p","freefall-client-core","-p","freefall-windows","--lib")
Invoke-FreefallStep "cargo" @("build","--locked","--manifest-path","../clients/Cargo.toml","-p","freefall-windows","--bin","freefall-windows","--release")
Invoke-FreefallStep "npm.cmd" @("ci")
Invoke-FreefallStep "npm.cmd" @("run","build")
Invoke-FreefallStep "cargo" @("build","--manifest-path","src-tauri/Cargo.toml","--locked","--release")
$dest=Join-Path $PSScriptRoot "dist/windows"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Copy-Item "../clients/target/release/freefall-windows.exe" $dest
Copy-Item "src-tauri/target/release/freefall-panel.exe" $dest
Compress-Archive -Path "$dest/*" -DestinationPath "dist/Freefall-Windows-Preview.zip" -Force
Write-Output "Portable build in $dest. Start the Python brain separately for Preview and Guide."
