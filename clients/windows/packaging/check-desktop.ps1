<#
.SYNOPSIS
  Verify the installed Freefall App shortcut, offline demo and Stop button.

.DESCRIPTION
  Run on a disposable interactive Windows desktop after installing the MSI.
  The control checks operate only on the launched app. The demo uses a fresh
  profile and the built-in scripted model in Dry-run mode.
#>
param(
  [Parameter(Mandatory = $true)] [string] $Shortcut,
  [Parameter(Mandatory = $true)] [string] $Exe
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest
Add-Type -AssemblyName UIAutomationClient
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class FreefallSmokeControls {
    const uint WM_SETTEXT = 0x000c;
    const uint WM_GETTEXT = 0x000d;
    const uint WM_COMMAND = 0x0111;
    const uint SMTO_ABORTIFHUNG = 2;

    [DllImport("user32.dll")]
    public static extern IntPtr GetDlgItem(IntPtr window, int id);

    [DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW", CharSet = CharSet.Unicode)]
    static extern IntPtr Read(IntPtr window, uint message, IntPtr wParam, StringBuilder buffer, uint flags, uint timeout, out IntPtr result);

    [DllImport("user32.dll", EntryPoint = "SendMessageTimeoutW", CharSet = CharSet.Unicode)]
    static extern IntPtr Write(IntPtr window, uint message, IntPtr wParam, string text, uint flags, uint timeout, out IntPtr result);

    [DllImport("user32.dll", EntryPoint = "PostMessageW", SetLastError = true)]
    static extern bool Post(IntPtr window, uint message, IntPtr wParam, IntPtr lParam);

    static IntPtr Control(IntPtr window, int id) {
        IntPtr control = GetDlgItem(window, id);
        if (control == IntPtr.Zero) throw new InvalidOperationException("Cannot find control " + id);
        return control;
    }

    public static string Text(IntPtr window, int id) {
        var buffer = new StringBuilder(8192);
        if (Read(Control(window, id), WM_GETTEXT, (IntPtr)buffer.Capacity, buffer, SMTO_ABORTIFHUNG, 3000, out _) == IntPtr.Zero)
            throw new InvalidOperationException("Cannot read control " + id);
        return buffer.ToString();
    }

    public static void SetText(IntPtr window, int id, string text) {
        if (Write(Control(window, id), WM_SETTEXT, IntPtr.Zero, text, SMTO_ABORTIFHUNG, 3000, out IntPtr result) == IntPtr.Zero || result == IntPtr.Zero)
            throw new InvalidOperationException("Cannot set text for control " + id);
    }

    public static void Click(IntPtr window, int id) {
        // BN_CLICKED is zero, so wParam contains just the ID.
        if (!Post(window, WM_COMMAND, (IntPtr)id, Control(window, id)))
            throw new InvalidOperationException("Cannot invoke button " + id);
    }
}
'@

function Wait-ForValue([string] $Description, [scriptblock] $Probe) {
  $Deadline = [DateTime]::UtcNow.AddSeconds(30)
  do {
    $Value = & $Probe
    if ($Value) { return $Value }
    Start-Sleep -Milliseconds 100
  } while ([DateTime]::UtcNow -lt $Deadline)
  throw "Timed out waiting for $Description"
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
$MainWindow = [IntPtr]::Zero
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
      Where-Object { [FreefallSmokeControls]::GetDlgItem([IntPtr]$_.Current.NativeWindowHandle, 101) -ne [IntPtr]::Zero } |
      Select-Object -First 1
  }
  Write-Host "Start menu: launched the installed Freefall App"

  # The Win32 controls are addressed by their dialog IDs. Some stock controls
  # on the runner expose no UI Automation Value or Selection pattern.
  $MainWindow = [IntPtr]$Window.Current.NativeWindowHandle
  $Ask = 101
  $History = 105
  $Send = 1
  $Stop = 102
  $Status = 104
  $Model = 106
  $Mode = 103
  if ([FreefallSmokeControls]::Text($MainWindow, $Model) -cne "fake:demo") { throw "The desktop did not load the no-key demo model" }
  if ([FreefallSmokeControls]::Text($MainWindow, $Mode) -notlike "Dry-run*") {
    throw "The desktop did not load Dry-run mode"
  }
  Write-Host "Desktop settings: no-key demo and Dry-run mode"
  [FreefallSmokeControls]::SetText($MainWindow, $Ask, "Run the offline installation demo")
  [FreefallSmokeControls]::Click($MainWindow, $Send)
  $Consent = Wait-ForValue "the first-request recipient disclosure" {
    foreach ($Candidate in $Root.FindAll([Windows.Automation.TreeScope]::Children, $ByProcess)) {
      $Copy = $Candidate.FindAll([Windows.Automation.TreeScope]::Descendants, [Windows.Automation.Condition]::TrueCondition)
      if ($Copy | Where-Object { $_.Current.Name -like "*shares microphone audio*" }) { return $Candidate }
    }
  }
  [FreefallSmokeControls]::Click([IntPtr]$Consent.Current.NativeWindowHandle, 1)
  Write-Host "First-use recipient disclosure: shown and accepted"
  Wait-ForValue "the no-key demo completion" {
    $Log = [FreefallSmokeControls]::Text($MainWindow, $History)
    $Log.Contains("This is a dry run.") -and $Log.Contains("Done: Run the offline installation demo")
  } | Out-Null
  Write-Host "No-key demo: completed in Dry-run mode"

  [FreefallSmokeControls]::SetText($MainWindow, $Ask, "Stop the second offline demo")
  [FreefallSmokeControls]::Click($MainWindow, $Send)
  Wait-ForValue "the second request to reach the brain" {
    [FreefallSmokeControls]::Text($MainWindow, $History).Contains("> Stop the second offline demo")
  } | Out-Null
  [FreefallSmokeControls]::Click($MainWindow, $Stop)
  Wait-ForValue "the Stop status" { [FreefallSmokeControls]::Text($MainWindow, $Status) -ceq "Stopped" } | Out-Null
  Start-Sleep -Seconds 8
  if ([FreefallSmokeControls]::Text($MainWindow, $History).Contains("Done: Stop the second offline demo")) {
    throw "The stopped request reported completion"
  }
  [FreefallSmokeControls]::SetText($MainWindow, $Ask, "Run again after Stop")
  [FreefallSmokeControls]::Click($MainWindow, $Send)
  Wait-ForValue "a fresh demo after Stop" {
    [FreefallSmokeControls]::Text($MainWindow, $History).Contains("Done: Run again after Stop")
  } | Out-Null
  Write-Host "Stop: cancelled the in-flight demo and a subsequent request completed"
} catch {
  if ($MainWindow -ne [IntPtr]::Zero) {
    try {
      Write-Warning ("Desktop status: " + [FreefallSmokeControls]::Text($MainWindow, 104))
      Write-Warning ("Desktop demo history: " + [FreefallSmokeControls]::Text($MainWindow, 105))
    } catch {
      Write-Warning "The desktop window was unavailable for diagnostics"
    }
  }
  throw
} finally {
  if ($Process) { Stop-Process -InputObject $Process -ErrorAction SilentlyContinue; $null = $Process.WaitForExit(5000) }
  foreach ($Name in $SavedEnvironment.Keys) {
    [Environment]::SetEnvironmentVariable($Name, $SavedEnvironment[$Name], "Process")
  }
}
