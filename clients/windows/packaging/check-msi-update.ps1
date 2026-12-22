<#
.SYNOPSIS
  Prove the built-in updates on Windows from clean x64 MSI installs.

.DESCRIPTION
  Run on an interactive Windows 10 22H2 or Windows 11 x64 desktop, elevated
  (per-machine MSI installs). Starts from two installers of the same checkout
  (build-msi.ps1 -Version 0.2.0 and 0.3.0) and a fake GitHub on 127.0.0.1
  with a throwaway update key (tests/fake_github.py; the feed and the key
  reach the brain through FREEFALL_UPDATE_TEST_FEED and
  FREEFALL_UPDATE_TEST_KEYS, never a shipped key).

  It installs 0.2.0, checks that this build (which ships no update key)
  only points at the releases page, that the opt-in daily check makes no
  request while it is off and, once on, asks GitHub once and only tells
  (the Ask page's note), then checks the prompts: "Download?" with Later and
  Release notes, Download verifying the MSI (signed manifest, SHA-256 and
  its Authenticode signature) before "Ready. Restart and install?", Restart
  waiting for a running task ("Stop the current task first"), then the
  helper installing 0.3.0 after the app quit and opening it again. The new
  build's brain confirms the update (no rollback offered). With the new
  build's brain broken, two failed starts ask "Go back to Freefall 0.2.0?"
  and the helper uninstalls 0.3.0, installs the kept previous MSI (Windows
  Installer's cached package of 0.2.0) and opens the old build again. Finally
  it quits and uninstalls cleanly. Leaves the logs in -LogDir.
#>
param(
  [Parameter(Mandatory = $true)] [string] $Msi,
  [Parameter(Mandatory = $true)] [string] $NextMsi,
  [string] $LogDir = (Join-Path $env:TEMP "freefall-msi-update")
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

if (-not (Test-Path -LiteralPath $Msi)) { throw "MSI not found: $Msi" }
if (-not (Test-Path -LiteralPath $NextMsi)) { throw "next MSI not found: $NextMsi" }
$Msi = (Resolve-Path -LiteralPath $Msi).Path
$NextMsi = (Resolve-Path -LiteralPath $NextMsi).Path
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$CdpPort = 9222
$CdpBase = "http://127.0.0.1:$CdpPort"

Add-Type @"
using System;
using System.Runtime.InteropServices;
public static class FreefallTrayNative {
  [DllImport("user32.dll", CharSet=CharSet.Unicode)]
  public static extern IntPtr FindWindow(string cls, string title);
  [DllImport("user32.dll")]
  public static extern bool PostMessage(IntPtr hwnd, uint msg, IntPtr wparam, IntPtr lparam);
}
"@

$Refs = @("System.dll", "System.Core.dll")
if ($PSVersionTable.PSEdition -eq "Core") {
  $Refs += @("System.Net.WebSockets", "System.Net.WebSockets.Client")
}
Add-Type -ReferencedAssemblies $Refs @"
using System;
using System.Net.WebSockets;
using System.Text;
using System.Threading;
public static class FreefallSocket {
  public static string Send(string wsUrl, string json, int timeoutMs) {
    using (var ws = new ClientWebSocket()) {
      var cts = new CancellationTokenSource(timeoutMs);
      ws.ConnectAsync(new Uri(wsUrl), cts.Token).GetAwaiter().GetResult();
      var bytes = Encoding.UTF8.GetBytes(json);
      ws.SendAsync(new ArraySegment<byte>(bytes), WebSocketMessageType.Text, true, cts.Token)
        .GetAwaiter().GetResult();
      var buffer = new byte[65536];
      while (true) {
        var text = new StringBuilder();
        WebSocketReceiveResult r;
        do {
          r = ws.ReceiveAsync(new ArraySegment<byte>(buffer), cts.Token).GetAwaiter().GetResult();
          if (r.MessageType == WebSocketMessageType.Close) break;
          text.Append(Encoding.UTF8.GetString(buffer, 0, r.Count));
        } while (!r.EndOfMessage);
        if (r.MessageType == WebSocketMessageType.Close) {
          throw new InvalidOperationException("the page closed the debugging socket");
        }
        string message = text.ToString();
        if (message.Contains("result") || message.Contains("error")) { return message; }
      }
    }
  }
}
"@

$Here = $PSScriptRoot
$Checkout = (Resolve-Path -LiteralPath (Join-Path $Here "..\..\..")).Path
$Py = Join-Path $Here "out\stage\brain\python\python.exe"
$Fake = Join-Path $Checkout "tests\fake_github.py"
$Install = Join-Path $env:ProgramFiles "Freefall"
$TrayExe = Join-Path $Install "bin\freefall-tray.exe"
$Shortcut = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\Freefall.lnk"
$LocalApp = Join-Path $env:LOCALAPPDATA "Freefall"
$Settings = Join-Path $LocalApp "settings.ini"
$StateFile = Join-Path $LocalApp "update-state.json"
$Previous = Join-Path $LocalApp "Freefall-previous.msi"
$Downloaded = Join-Path $LocalApp "Updates\Freefall-windows-x64.msi"

$Feed = Join-Path $LogDir "feed"
$Key = Join-Path $LogDir "key.b64"
$Keys = Join-Path $LogDir "keys.json"
$PortFile = Join-Path $LogDir "port"
$Requests = Join-Path $LogDir "requests.log"
$Release = Join-Path $Feed "v0.3.0"

$Installed = $false
$AppPid = $null
$Server = $null
$OldKeys = @{}
$EnvNames = @("OPENAI_API_KEY", "FREEFALL_FAKE_CHUNK_MS", "FREEFALL_DATA_DIR", "FREEFALL_UI_THEME",
              "FREEFALL_UI_BROWSER_ARGS", "FREEFALL_UPDATE_TEST_FEED", "FREEFALL_UPDATE_TEST_KEYS",
              "FREEFALL_WINDOWS_PYTHON", "FREEFALL_PYTHON")

function Restore-Env {
  foreach ($k in $EnvNames) {
    if ($OldKeys.ContainsKey($k) -and $null -ne $OldKeys[$k]) {
      Set-Item -Path "Env:$k" -Value $OldKeys[$k]
    } else {
      Remove-Item -Path "Env:$k" -ErrorAction SilentlyContinue
    }
  }
}

$Zero = [IntPtr]::Zero

function Find-Window([string] $Name) {
  $h = [FreefallTrayNative]::FindWindow("FreefallWindow", $Name)
  if ($h -eq $Zero) { return $null }
  return $h
}

function Wait-Until([scriptblock] $Test, [string] $What, [int] $Seconds = 30) {
  $deadline = (Get-Date).AddSeconds($Seconds)
  while ((Get-Date) -lt $deadline) {
    try {
      $got = & $Test
      if ($got) { return $got }
    } catch { }
    Start-Sleep -Milliseconds 200
  }
  throw "timed out waiting for $What"
}

function Wait-Window([string] $Name, [int] $Seconds = 30) {
  return Wait-Until { Find-Window $Name } "window '$Name'" $Seconds
}

function Wait-No-Window([string] $Name, [int] $Seconds = 20) {
  Wait-Until { if (-not (Find-Window $Name)) { $true } else { $false } } "window '$Name' to close" $Seconds | Out-Null
}

function Wait-ProcessExit([int] $Id, [int] $Seconds = 20) {
  $deadline = (Get-Date).AddSeconds($Seconds)
  while ((Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $Id -ErrorAction SilentlyContinue)) { return }
    Start-Sleep -Milliseconds 100
  }
  throw "process $Id did not exit"
}

function Get-TrayProcess {
  return @(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue) | Select-Object -First 1
}

# The tray shows no window at startup: a second launch of the single
# instance asks the first one to show its Ask window (one instance per user).
function Show-Ask([int] $Seconds = 40) {
  Wait-Until { Find-Window "Freefall" } "the tray window" 30 | Out-Null
  $second = Start-Process -FilePath $TrayExe -PassThru -Wait
  if ($second.ExitCode -ne 0) { throw "the second launch failed with $($second.ExitCode)" }
  return Wait-Window "Ask Freefall" $Seconds
}

function Get-JsString([string] $Text) {
  return '"' + $Text.Replace('\', '\\').Replace('"', '\"') + '"'
}

function Get-CdpTarget([string] $Kind, [int] $Seconds = 30) {
  return Wait-Until {
    $found = $null
    try {
      # Invoke-RestMethod hands a JSON array back as one object in Windows
      # PowerShell 5.1: parse the page's text instead, so each target is one.
      $page = Invoke-WebRequest -Uri "$CdpBase/json" -UseBasicParsing -TimeoutSec 2
      $targets = $page.Content | ConvertFrom-Json
      foreach ($t in $targets) {
        if (([string]$t.type -eq "page") -and ([string]$t.url -like "*kind=$Kind*")) {
          $found = [string]$t.webSocketDebuggerUrl
        }
      }
    } catch { }
    $found
  } "the $Kind page in WebView2" $Seconds
}

function Get-JsValue([string] $Kind, [string] $Script) {
  $wsUrl = Get-CdpTarget $Kind 5
  $message = @{
    id = 1
    method = "Runtime.evaluate"
    params = @{ expression = $Script; returnByValue = $true; awaitPromise = $true }
  } | ConvertTo-Json -Compress -Depth 5
  $raw = [string][FreefallSocket]::Send($wsUrl, $message, 10000)
  $reply = $raw | ConvertFrom-Json
  $errInfo = $reply.PSObject.Properties["error"]
  if ($errInfo -and $errInfo.Value) { throw "page script failed: $($errInfo.Value.message)" }
  $excInfo = $reply.result.PSObject.Properties["exceptionDetails"]
  if ($excInfo -and $excInfo.Value) {
    throw "page script threw: $($excInfo.Value.text)"
  }
  return $reply.result.result.value
}

# A page script that may wait for a busy page (WebView2 still drawing):
# retried for a few seconds before the failure is passed on.
function Get-JsValueRetry([string] $Kind, [string] $Script) {
  $deadline = (Get-Date).AddSeconds(15)
  while ($true) {
    try {
      return Get-JsValue $Kind $Script
    } catch {
      if ((Get-Date) -ge $deadline) { throw }
      Start-Sleep -Milliseconds 250
    }
  }
}

function Get-PageText([string] $Kind) {
  return [string](Get-JsValue $Kind "document.body ? document.body.innerText : ''")
}

function Get-TextWhen([string] $Kind, [string] $Needle, [int] $Seconds = 30) {
  $deadline = (Get-Date).AddSeconds($Seconds)
  $last = ""
  while ((Get-Date) -lt $deadline) {
    try {
      $last = Get-PageText $Kind
      if ($last -like "*$Needle*") { return $last }
    } catch { }
    Start-Sleep -Milliseconds 250
  }
  throw "text '$Needle' did not appear in the $Kind page; last text was:`n$last"
}

function Invoke-PageClick([string] $Kind, [string] $Text) {
  $js = "(() => { const b = Array.from(document.querySelectorAll('button')).find(x => (x.textContent || '').trim() === " +
    (Get-JsString $Text) + "); if (!b) return 'missing'; b.click(); return 'clicked'; })()"
  $got = [string](Get-JsValueRetry $Kind $js)
  if ($got -ne "clicked") { throw "button '$Text' was not found in the $Kind page (got '$got')" }
}

function Set-AskText([string] $Text) {
  $js = "(() => { const i = document.querySelector('input'); if (!i) return 'missing'; " +
    "const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set; " +
    "set.call(i, " + (Get-JsString $Text) + "); " +
    "i.dispatchEvent(new Event('input', { bubbles: true })); return 'set:' + i.value; })()"
  $got = [string](Get-JsValue "ask" $js)
  if ($got -ne "set:$Text") { throw "the Ask field did not take the text (got '$got')" }
}

function Post-TrayCommand([int] $Id) {
  $tray = Wait-Until {
    $h = [FreefallTrayNative]::FindWindow("FreefallWindow", "Freefall")
    if ($h -ne [IntPtr]::Zero) { $h } else { $null }
  } "the tray window"
  # WM_COMMAND, button-like code 0, the menu id in wParam.
  if (-not [FreefallTrayNative]::PostMessage($tray, 0x0111, [IntPtr]$Id, [IntPtr]::Zero)) {
    throw "could not post tray command $Id"
  }
}

# The installed Freefall product's version, from Windows Installer's own
# registry (InstallProperties: DisplayName and DisplayVersion).
function Get-InstalledVersion {
  $root = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Installer\UserData\S-1-5-18\Products"
  foreach ($key in @(Get-ChildItem -LiteralPath $root -ErrorAction SilentlyContinue)) {
    $props = Join-Path $key.PSPath "InstallProperties"
    if (Test-Path -LiteralPath $props) {
      $p = Get-ItemProperty -LiteralPath $props
      if ($p.PSObject.Properties['DisplayName'] -and [string]$p.DisplayName -eq "Freefall") {
        if ($p.PSObject.Properties['DisplayVersion']) { return [string]$p.DisplayVersion }
        return $null
      }
    }
  }
  return $null
}

function Uninstall-Freefall {
  $products = @(Get-ChildItem 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall' -ErrorAction SilentlyContinue |
    Get-ItemProperty -ErrorAction SilentlyContinue |
    Where-Object { $_.PSObject.Properties['DisplayName'] -and $_.DisplayName -eq 'Freefall' })
  foreach ($p in $products) {
    $arg = '/x ' + $p.PSChildName + ' /qn /norestart'
    $proc = Start-Process msiexec.exe -Wait -PassThru -ArgumentList $arg
    if ($proc.ExitCode -ne 0 -and $proc.ExitCode -ne 3010 -and $proc.ExitCode -ne 1605) {
      throw "msiexec /x $($p.PSChildName) failed with $($proc.ExitCode)"
    }
  }
}

function Requests {
  if (Test-Path -LiteralPath $Requests) { return @(Get-Content -LiteralPath $Requests) }
  return @()
}

try {
  foreach ($p in @(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue)) {
    Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
  }
  Uninstall-Freefall
  if (Test-Path -LiteralPath $LocalApp) { Remove-Item -LiteralPath $LocalApp -Recurse -Force }
  # Files a run that failed left in the install folder (a renamed
  # python.exe.off, say) are not the MSI's to remove: clear them first.
  if (Test-Path -LiteralPath $Install) { Remove-Item -LiteralPath $Install -Recurse -Force }
  if (Test-Path -LiteralPath $Install) { throw "not a clean install: $Install still exists" }
  foreach ($k in $EnvNames) { $OldKeys[$k] = [Environment]::GetEnvironmentVariable($k) }
  if (-not (Test-Path -LiteralPath $Py)) {
    throw "the staged brain's Python is missing: $Py (run build-msi.ps1 first, or build the 0.3.0 MSI last)"
  }

  Write-Host "1/9 fixtures: a fake GitHub and a throwaway update key"
  Remove-Item -LiteralPath $Feed -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $PortFile -Force -ErrorAction SilentlyContinue
  Remove-Item -LiteralPath $Requests -Force -ErrorAction SilentlyContinue
  & $Py -I $Fake keygen --private $Key --public $Keys | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "fake_github keygen failed" }
  & $Py -I $Fake release --dir $Feed --version 0.3.0 --asset "windows-x64=$NextMsi" --key $Key | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "fake_github release failed" }
  $Server = Start-Process -FilePath $Py -ArgumentList @("-I", $Fake, "serve", "--dir", $Feed, "--port-file", $PortFile, "--log", $Requests) -PassThru -WindowStyle Hidden
  Wait-Until { if (Test-Path -LiteralPath $PortFile) { (Get-Item -LiteralPath $PortFile).Length -gt 0 } else { $false } } "the fake GitHub to start" 30 | Out-Null
  $FeedUrl = "http://127.0.0.1:$((Get-Content -LiteralPath $PortFile -Raw).Trim())"
  Write-Host "  fake GitHub at $FeedUrl"

  Write-Host "2/9 clean 0.2.0 MSI install"
  $installLog = Join-Path $LogDir "install.log"
  $p = Start-Process msiexec.exe -Wait -PassThru -ArgumentList "/i `"$Msi`" /qn /norestart /l*v `"$installLog`""
  if ($p.ExitCode -ne 0) { throw "msiexec /i failed with $($p.ExitCode); see $installLog" }
  $Installed = $true
  if (-not (Test-Path -LiteralPath $TrayExe)) { throw "install is missing $TrayExe" }
  if (-not (Test-Path -LiteralPath $Shortcut)) { throw "install is missing $Shortcut" }
  if ((Get-InstalledVersion) -ne "0.2.0") { throw "installed version is $(Get-InstalledVersion)" }

  New-Item -ItemType Directory -Force -Path $LocalApp | Out-Null
  Set-Content -LiteralPath $Settings -Value @("onboarded=1", "demo=1") -Encoding ASCII
  $env:OPENAI_API_KEY = "sk-freefall-msi-test-not-a-real-key"
  $env:FREEFALL_FAKE_CHUNK_MS = "400"
  $env:FREEFALL_UI_BROWSER_ARGS = "--remote-debugging-port=$CdpPort"
  $env:FREEFALL_UPDATE_TEST_FEED = ""
  $env:FREEFALL_UPDATE_TEST_KEYS = ""

  Write-Host "3/9 with no update key shipped, Check for Updates only points to the releases page"
  $tray = Start-Process -FilePath $TrayExe -PassThru
  $AppPid = $tray.Id
  $ask = Show-Ask 40
  Post-TrayCommand 1009
  $prompt = Wait-Window "Freefall update" 30
  $text = Get-TextWhen "update" "no update key" 30
  foreach ($needle in @("This build has no update key, so it cannot verify updates. Download new versions from the releases page.",
                        "OK", "View releases")) {
    if ($text -notlike "*$needle*") { throw "the no-key prompt is missing: $needle" }
  }
  Invoke-PageClick "update" "OK"
  Wait-No-Window "Freefall update"
  Post-TrayCommand 1005
  Wait-ProcessExit $AppPid 20
  Write-Host "  no update key: the prompt names the releases page and sends nothing"

  Write-Host "4/9 opt-in daily check: off by default, then on (it asks once and only tells)"
  Remove-Item -LiteralPath $Requests -Force -ErrorAction SilentlyContinue
  $tray = Start-Process -FilePath $TrayExe -PassThru
  $AppPid = $tray.Id
  $ask = Show-Ask 40
  Start-Sleep -Seconds 36
  if (@(Requests).Count -ne 0) { throw "the daily check ran while it was off: $(@(Requests) -join ', ')" }
  $askText = Get-PageText "ask"
  if ($askText -like "*is available (you have*") { throw "an update note appeared while the daily check was off" }
  Post-TrayCommand 1005
  Wait-ProcessExit $AppPid 20
  Write-Host "  off: no request in 36 s"

  Set-Content -LiteralPath $Settings -Value @("onboarded=1", "demo=1", "update_daily=1") -Encoding ASCII
  $env:FREEFALL_UPDATE_TEST_FEED = $FeedUrl
  $env:FREEFALL_UPDATE_TEST_KEYS = $Keys
  $tray = Start-Process -FilePath $TrayExe -PassThru
  $AppPid = $tray.Id
  $ask = Show-Ask 40
  $note = Wait-Until {
    $t = Get-PageText "ask"
    if ($t -like "*Freefall 0.3.0 is available (you have 0.2.0).*" -and $t -like "*Download*" -and $t -like "*Later*") { $t } else { $null }
  } "the Ask page to show the daily check's note" 60
  $seen = Requests
  if (@($seen | Where-Object { $_ -like "GET /api/repos/*/releases*" }).Count -ne 1) {
    throw "the daily check did not ask once: $($seen -join ', ')"
  }
  if (@($seen | Where-Object { $_ -like "*Freefall-windows-x64.msi*" }).Count -ne 0) {
    throw "the daily check downloaded the MSI by itself: $($seen -join ', ')"
  }
  Invoke-PageClick "ask" "Later"
  Wait-Until { if ((Get-PageText "ask") -notlike "*is available (you have*") { $true } else { $false } } "the update note to go away" 10 | Out-Null
  Write-Host "  on: one releases request, the Ask note shows, nothing downloaded"

  Write-Host "5/9 Check for Updates asks to download; Later keeps the offer; Download verifies the MSI"
  $before = @(Requests).Count
  Post-TrayCommand 1009
  $text = Get-TextWhen "update" "Freefall 0.3.0 is available (you have 0.2.0). Download?" 30
  foreach ($needle in @("from GitHub", "Freefall checks its signature before anything is installed.",
                        "Download", "Later", "Release notes")) {
    if ($text -notlike "*$needle*") { throw "the download prompt is missing: $needle" }
  }
  if (@(Requests).Count -ne $before) { throw "asking to download asked GitHub again" }
  Invoke-PageClick "update" "Later"
  Wait-No-Window "Freefall update"
  if ((Get-InstalledVersion) -ne "0.2.0") { throw "Later changed the installed app" }
  Post-TrayCommand 1009
  Get-TextWhen "update" "Freefall 0.3.0 is available (you have 0.2.0). Download?" 30 | Out-Null
  Invoke-PageClick "update" "Download"
  Wait-No-Window "Freefall update"
  $ready = Get-TextWhen "update" "Ready. Restart and install?" 120
  foreach ($needle in @("Freefall 0.3.0 is downloaded and verified. Freefall quits and opens again.",
                        "This build is not signed. Freefall checked the signed update manifest and the download's SHA-256 instead. When the update installs, Windows asks you to allow Freefall to make changes.",
                        "Restart", "Later")) {
    if ($ready -notlike "*$needle*") { throw "the restart prompt is missing: $needle" }
  }
  if ((Get-InstalledVersion) -ne "0.2.0") { throw "Download changed the installed app" }
  if (-not (Test-Path -LiteralPath $Downloaded)) { throw "the verified MSI was not kept until the install" }
  if (@(Requests | Where-Object { $_ -like "*Freefall-windows-x64.msi*" }).Count -lt 1) { throw "the MSI was not downloaded" }
  Write-Host "  the MSI matched the signed manifest and SHA-256; Restart still waits for the user"

  Write-Host "6/9 Restart waits for a running task, then installs 0.3.0 and opens it again"
  Set-AskText "show me a dry run"
  Invoke-PageClick "ask" "Ask"
  Start-Sleep -Milliseconds 400
  Invoke-PageClick "update" "Restart"
  $gate = Get-TextWhen "update" "Stop the current task first. Freefall restarts to install the update." 10
  Invoke-PageClick "update" "OK"
  Wait-No-Window "Freefall update"
  Post-TrayCommand 1004
  Get-TextWhen "ask" "Status: Stopped" 20 | Out-Null
  if ((Get-InstalledVersion) -ne "0.2.0") { throw "a task running did not stop the install" }
  Post-TrayCommand 1009
  Get-TextWhen "update" "Ready. Restart and install?" 30 | Out-Null
  $oldPid = $AppPid
  Invoke-PageClick "update" "Restart"
  Wait-Until { if (-not (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) { $true } else { $false } } "the old app to quit" 30 | Out-Null
  Wait-Until { if ((Get-InstalledVersion) -eq "0.3.0") { $true } else { $false } } "the installed 0.3.0 MSI" 900 | Out-Null
  $newTray = Wait-Until { @(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue) | Where-Object { $_.Id -ne $oldPid } | Select-Object -First 1 } "the installed app to start again" 60
  $AppPid = $newTray.Id
  $ask = Show-Ask 40
  if (-not (Test-Path -LiteralPath $Previous)) { throw "the previous MSI was not kept for a rollback" }
  $st = Wait-Until {
    if (Test-Path -LiteralPath $StateFile) {
      $s = Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json
      if ($s.fromVersion -eq "0.2.0" -and $s.toVersion -eq "0.3.0") { $s } else { $null }
    } else { $null }
  } "the update state" 30
  Wait-Until {
    $s = Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json
    if ($s.healthy -eq $true -and $s.launches -ge 1) { $true } else { $false }
  } "the new build's brain to confirm the update" 40 | Out-Null
  Start-Sleep -Seconds 2
  if (Find-Window "Freefall update") { throw "a rollback was offered although the brain started" }
  if (Test-Path -LiteralPath $Downloaded) { throw "the downloaded MSI was not cleaned up" }
  Write-Host "  upgraded 0.2.0 to 0.3.0, the previous MSI kept, the brain confirmed it, no rollback offered"

  Write-Host "7/9 the new build's brain fails twice: Go back to 0.2.0 is offered and rolls the MSI back"
  Post-TrayCommand 1005
  Wait-ProcessExit $AppPid 20
  $pyExe = Join-Path $Install "brain\python\python.exe"
  Rename-Item -LiteralPath $pyExe -NewName "python.exe.off"
  # The new build's brain fails from its first start: the update has not
  # been confirmed yet (the first good start is what sets healthy).
  $st = Get-Content -LiteralPath $StateFile -Raw | ConvertFrom-Json
  $st.healthy = $false
  $st.launches = 0
  $st.brainFailures = 0
  # ASCII, not UTF8: Windows PowerShell's UTF8 writes a byte order mark,
  # which the app's JSON reader does not take.
  Set-Content -LiteralPath $StateFile -Value ($st | ConvertTo-Json) -Encoding ASCII
  $tray = Start-Process -FilePath $TrayExe -PassThru
  $AppPid = $tray.Id
  $ask = Show-Ask 40
  Get-TextWhen "ask" "Status: The bundled brain is missing" 40 | Out-Null
  if (Find-Window "Freefall update") { throw "a rollback was offered after one failed start" }
  Post-TrayCommand 1003
  $rollback = Wait-Window "Freefall update" 30
  $text = Get-TextWhen "update" "Go back to Freefall 0.2.0?" 20
  foreach ($needle in @("Freefall 0.3.0's brain did not start twice in a row. Going back restores the version you had before the update.",
                        "Go back to 0.2.0", "Keep 0.3.0")) {
    if ($text -notlike "*$needle*") { throw "the rollback prompt is missing: $needle" }
  }
  $oldPid = $AppPid
  Invoke-PageClick "update" "Go back to 0.2.0"
  Wait-Until { if (-not (Get-Process -Id $oldPid -ErrorAction SilentlyContinue)) { $true } else { $false } } "the failed app to quit" 30 | Out-Null
  Wait-Until { if ((Get-InstalledVersion) -eq "0.2.0") { $true } else { $false } } "the rolled-back 0.2.0 MSI" 900 | Out-Null
  $oldTray = Wait-Until { @(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue) | Where-Object { $_.Id -ne $oldPid } | Select-Object -First 1 } "the old app to start again" 60
  $AppPid = $oldTray.Id
  $ask = Show-Ask 40
  if (Test-Path -LiteralPath $StateFile) { throw "the update state was not cleared by the rollback" }
  if (Test-Path -LiteralPath $Previous) { throw "the kept previous MSI was not removed by the rollback" }
  if (Test-Path -LiteralPath $Downloaded) { throw "a download was left after the rollback" }
  Write-Host "  rolled back to 0.2.0, the state and the kept MSI cleared"

  Write-Host "8/9 a bad release signature is refused: never downloaded or installed"
  Post-TrayCommand 1005
  Wait-ProcessExit $AppPid 20
  # 64 zero bytes in base64: a well-formed signature that is not Freefall's.
  Set-Content -LiteralPath (Join-Path $Release "freefall-update.json.sig") -Value (("A" * 86) + "==") -Encoding ASCII
  $tray = Start-Process -FilePath $TrayExe -PassThru
  $AppPid = $tray.Id
  $ask = Show-Ask 40
  Post-TrayCommand 1009
  $text = Wait-Until {
    if (Find-Window "Freefall update") {
      $t = Get-PageText "update"
      if ($t -like "*not signed by Freefall*") { $t } else { $null }
    } else { $null }
  } "the bad signature to be refused" 40
  if ($text -notlike "*Freefall could not update*") { throw "the refusal prompt is missing its title: $text" }
  if ($text -notlike "*The update is not signed by Freefall's update key, so it was refused.*") {
    throw "the refusal does not name the key: $text"
  }
  Invoke-PageClick "update" "OK"
  Wait-No-Window "Freefall update"
  if ((Get-InstalledVersion) -ne "0.2.0") { throw "a refused update changed the installed app" }
  Write-Host "  the bad signature was refused and nothing was installed"

  Write-Host "9/9 quit and uninstall cleanly"
  Post-TrayCommand 1005
  Wait-ProcessExit $AppPid 20
  $uninstallLog = Join-Path $LogDir "uninstall.log"
  $u = Start-Process msiexec.exe -Wait -PassThru -ArgumentList "/x `"$Msi`" /qn /norestart /l*v `"$uninstallLog`""
  if ($u.ExitCode -ne 0) { throw "msiexec /x failed with $($u.ExitCode); see $uninstallLog" }
  $Installed = $false
  if (Test-Path -LiteralPath $TrayExe) { throw "uninstall left $TrayExe" }
  if (Test-Path -LiteralPath $Shortcut) { throw "uninstall left $Shortcut" }
  if ((Get-InstalledVersion) -ne $null) { throw "uninstall left a Freefall product: $(Get-InstalledVersion)" }
  Write-Host "PASS: no-key check, opt-in daily check, explicit prompts, signed MSI verification, upgrade, rollback and uninstall"
} finally {
  Restore-Env
  if ($AppPid) {
    $app = Get-Process -Id $AppPid -ErrorAction SilentlyContinue
    if ($app) {
      try { Post-TrayCommand 1005 } catch { }
      Start-Sleep -Milliseconds 500
      if (Get-Process -Id $AppPid -ErrorAction SilentlyContinue) { Stop-Process -Id $AppPid -Force -ErrorAction SilentlyContinue }
    }
  }
  foreach ($p in @(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue)) {
    Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
  }
  if ($Server -and -not $Server.HasExited) { Stop-Process -Id $Server.Id -Force -ErrorAction SilentlyContinue }
  if ($Installed) {
    Start-Process msiexec.exe -Wait -PassThru -ArgumentList "/x `"$Msi`" /qn /norestart" | Out-Null
  }
}
