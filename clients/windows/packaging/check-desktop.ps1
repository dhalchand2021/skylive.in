<#
.SYNOPSIS
  Verify the installed Freefall App shortcut, offline demo and Stop button.

.DESCRIPTION
  Run on a disposable interactive Windows desktop after installing the MSI.
  UI Automation operates only on the launched app. The demo uses a fresh
  profile and the built-in scripted model in Dry-run mode.
#>
param(
  [Parameter(Mandatory = $true)] [string] $Shortcut,
  [Parameter(Mandatory = $true)] [string] $Exe
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
Add-Type -AssemblyName UIAutomationClient

function Wait-ForValue([string] $Description, [scriptblock] $Probe) {
  $Deadline = [DateTime]::UtcNow.AddSeconds(30)
  do {
    $Value = & $Probe
    if ($Value) { return $Value }
    Start-Sleep -Milliseconds 100
  } while ([DateTime]::UtcNow -lt $Deadline)
  throw "Timed out waiting for $Description"
}

function Find-Control($Window, [string] $Id) {
  $Match = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::AutomationIdProperty, $Id)
  $Window.FindFirst([Windows.Automation.TreeScope]::Descendants, $Match)
}

function Invoke-Button($Element) {
  $Element.GetCurrentPattern([Windows.Automation.InvokePattern]::Pattern).Invoke()
}

function Get-Value($Element) {
  $Element.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern).Current.Value
}

if (Get-Process -Name freefall-app -ErrorAction SilentlyContinue) { throw "A Freefall App process already exists" }
$Exe = (Resolve-Path -LiteralPath $Exe).ProviderPath
$Shortcut = (Resolve-Path -LiteralPath $Shortcut).ProviderPath
$Profile = [IO.Directory]::CreateTempSubdirectory("freefall-desktop-check-").FullName
$AppData = Join-Path $Profile "Freefall"
New-Item -ItemType Directory -Path $AppData | Out-Null
Set-Content -LiteralPath (Join-Path $AppData "app.txt") -Encoding utf8NoBOM -Value @("model=fake:demo", "mode=dry-run")

# The fake planner's first-token delay gives Stop a repeatable in-flight task.
$Environment = @{
  APPDATA = $Profile
  USERPROFILE = $Profile
  FREEFALL_DATA_DIR = Join-Path $Profile "brain"
  FREEFALL_DECIDER = "local"
  FREEFALL_FAKE_TTFT_MS = "7000"
}
$SavedEnvironment = @{}
$Process = $null
try {
  foreach ($Name in $Environment.Keys) {
    $SavedEnvironment[$Name] = [Environment]::GetEnvironmentVariable($Name, "Process")
    [Environment]::SetEnvironmentVariable($Name, $Environment[$Name], "Process")
  }
  Start-Process -FilePath $Shortcut
  $Process = Wait-ForValue "the installed application process" {
    Get-Process -Name freefall-app -ErrorAction SilentlyContinue |
      Where-Object { $_.Path -eq $Exe } | Select-Object -First 1
  }
  $ByProcess = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::ProcessIdProperty, [int]$Process.Id)
  $Root = [Windows.Automation.AutomationElement]::RootElement
  $Window = Wait-ForValue "the Freefall App window" {
    $Root.FindAll([Windows.Automation.TreeScope]::Children, $ByProcess) |
      Where-Object { Find-Control $_ "101" } | Select-Object -First 1
  }
  Write-Host "Start menu: launched the installed Freefall App"

  # Numeric UI Automation IDs come from the native app's dialog controls.
  $Ask = Find-Control $Window "101"
  $History = Find-Control $Window "105"
  $Send = Find-Control $Window "1"
  $Stop = Find-Control $Window "102"
  $Status = Find-Control $Window "104"
  $Model = Find-Control $Window "106"
  $Mode = Find-Control $Window "103"
  if ((Get-Value $Model) -cne "fake:demo") { throw "The desktop did not load the no-key demo model" }
  if ($Mode.GetCurrentPattern([Windows.Automation.SelectionPattern]::Pattern).Current.GetSelection()[0].Current.Name -notlike "Dry-run*") {
    throw "The desktop did not load Dry-run mode"
  }
  $AskValue = $Ask.GetCurrentPattern([Windows.Automation.ValuePattern]::Pattern)
  $AskValue.SetValue("Run the offline installation demo")
  Invoke-Button $Send
  $Consent = Wait-ForValue "the first-request recipient disclosure" {
    foreach ($Candidate in $Root.FindAll([Windows.Automation.TreeScope]::Children, $ByProcess)) {
      $Copy = $Candidate.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition)
      if ($Copy | Where-Object { $_.Current.Name -like "*shares microphone audio*" }) { return $Candidate }
    }
  }
  Invoke-Button (Find-Control $Consent "1")
  Wait-ForValue "the no-key demo completion" {
    $Log = Get-Value $History
    $Log.Contains("This is a dry run.") -and $Log.Contains("Done: Run the offline installation demo")
  } | Out-Null
  Write-Host "No-key demo: completed in Dry-run mode"

  $AskValue.SetValue("Stop the second offline demo")
  Invoke-Button $Send
  Wait-ForValue "the second request to reach the brain" { (Get-Value $History).Contains("> Stop the second offline demo") } | Out-Null
  Invoke-Button $Stop
  Wait-ForValue "the Stop status" { $Status.Current.Name -ceq "Stopped" } | Out-Null
  Start-Sleep -Seconds 8
  if ((Get-Value $History).Contains("Done: Stop the second offline demo")) {
    throw "The stopped request reported completion"
  }
  $AskValue.SetValue("Run again after Stop")
  Invoke-Button $Send
  Wait-ForValue "a fresh demo after Stop" {
    (Get-Value $History).Contains("Done: Run again after Stop")
  } | Out-Null
  Write-Host "Stop: cancelled the in-flight demo and a subsequent request completed"
} finally {
  if ($Process) { Stop-Process -InputObject $Process -ErrorAction SilentlyContinue; $null = $Process.WaitForExit(5000) }
  foreach ($Name in $SavedEnvironment.Keys) {
    [Environment]::SetEnvironmentVariable($Name, $SavedEnvironment[$Name], "Process")
  }
}
