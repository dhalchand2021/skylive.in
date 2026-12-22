# One command for a drive run from a source clone:
#
#   .\drive.ps1 "open Notepad and type hello"
#
# Starts the brain when nothing listens at the brain URL, builds the client
# when the release binary is missing, then runs the task in drive mode with
# the confirmations approved (--confirm-yes: the gate's plain refusals still
# stop the run). With -Loop it keeps asking for tasks and runs each one over
# the same brain: the sharing consent is remembered per recipient, so from
# the second task on you just type the next order. Switches:
#
#   -Loop           keep asking for tasks until an empty line
#   -Seconds N      task budget (default 600; hosted models answer slowly)
#   -Private NAME   act only inside one app's windows, e.g. -Private notepad
#   -Brain URL      another brain address (default ws://127.0.0.1:8765/v1/session)
#   -Confirm        yes (default) | ask | deny  -- deny stops at the first one
#
# The brain needs the keys in the environment before it starts
# (OPENROUTER_API_KEY, NVIDIA_API_KEY, DEEPSEEK_API_KEY, ...) and, for a
# hand-started one, drive_allowed = true in the user config.
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string]$Task,
    [switch]$Loop,
    [int]$Seconds = 600,
    [string]$Private,
    [string]$Brain = "ws://127.0.0.1:8765/v1/session",
    [ValidateSet("yes", "ask", "deny")]
    [string]$Confirm = "yes"
)

$ErrorActionPreference = "Stop"
$client = Join-Path $PSScriptRoot "..\target\release\freefall-windows.exe"
$brainPort = 8765
if ($Brain -match ":(\d+)/") { $brainPort = [int]$Matches[1] }

function Test-Port([int]$port) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $tcp.ConnectAsync("127.0.0.1", $port)
        if (-not $task.Wait(500)) { return $false }
        return $tcp.Connected
    } catch {
        return $false
    } finally {
        $tcp.Dispose()
    }
}

if (-not (Test-Path $client)) {
    Write-Host "Building the Windows client (first run only)..."
    Push-Location (Join-Path $PSScriptRoot "..")
    try {
        cargo build --locked --release
        if ($LASTEXITCODE -ne 0) { throw "cargo build failed" }
    } finally {
        Pop-Location
    }
}

$brainHere = $false
if (-not (Test-Port $brainPort)) {
    Write-Host "No brain answers on port ${brainPort}: starting one in its own window..."
    $python = (Get-Command python).Source
    Start-Process $python -ArgumentList "-m", "freefall.cli", "serve" -WindowStyle Minimized
    $started = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Port $brainPort) { $started = $true; break }
    }
    if (-not $started) {
        throw "The brain did not answer within a minute. Check its window for a missing key or a bad model id."
    }
    $brainHere = $true
    Write-Host "Brain is up. It keeps running in its own window; close that window to stop it."
}

$flags = @("--mode", "drive", "--act", "--seconds", "$Seconds", "--brain", $Brain, "--text", $Task)
if ($Private) { $flags += @("--private", $Private) }
switch ($Confirm) {
    "yes"  { $flags += "--confirm-yes" }
    "ask"  { $flags += "--confirm-ask" }
    "deny" { }
}

Write-Host ""
$code = 0
$i = 0
do {
    if ($Loop -and $i -gt 0) {
        $Task = Read-Host "Next task for the agent? (empty = exit)"
        if ([string]::IsNullOrWhiteSpace($Task)) { break }
    }
    $flags = @("--mode", "drive", "--act", "--seconds", "$Seconds", "--brain", $Brain, "--text", $Task)
    if ($Private) { $flags += @("--private", $Private) }
    switch ($Confirm) {
        "yes"  { $flags += "--confirm-yes" }
        "ask"  { $flags += "--confirm-ask" }
        "deny" { }
    }
    & $client @flags
    $code = $LASTEXITCODE
    $i = 1
} while ($Loop)
if ($brainHere) {
    Write-Host "`nThe brain this run started keeps running in its own window (taskbar)."
}
exit $code
