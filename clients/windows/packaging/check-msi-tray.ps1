<#
.SYNOPSIS
  Prove the Windows tray app from a clean x64 MSI install.

.DESCRIPTION
  Run on an interactive Windows 10 22H2 or Windows 11 x64 desktop. Installs the
  MSI, launches the Start menu shortcut, checks the first-run explanation, the
  Agent page's model picker and Share pickers (display and Private app), its
  Input mode picker (Drive waits for Allow Drive mode), Pointer speed,
  confirmation toggle and Drawing toggles (turning drawing off disables its
  visibility), the disclosure gate (Continue waits for the
  acceptance and asks again for a new recipient), the Permissions and Voice
  tabs (hold-to-talk keys, microphone picker, on-device speech models and
  spoken replies off by default, then turned on for a test reply and off
  again), the Live preview (Gemini Live and OpenAI Realtime providers, its
  switch, the microphone and sharing state, turned on, off and on again)
  and the no-key/no-network Demo, opens typed Ask, Status, Stop and Retry,
  checks the tray's sharing scope line, one instance per user and that Quit
  stops the brain the app started.
  Then starts a separate brain, checks the app uses it without owning it, keeps
  the existing CLI working, and uninstalls. Leaves the MSI logs in -LogDir.

  The tray dialogs are WebView2 pages hosting the React UI from bin\ui. The
  proof drives them over the DevTools protocol: for this run the app adds a
  loopback-only debugging port to its own WebView2 switches
  (FREEFALL_UI_BROWSER_ARGS=--remote-debugging-port=9222), and the script
  reads each page's text and clicks and types in its controls the way a user
  would.
#>
param(
  [Parameter(Mandatory = $true)] [string] $Msi,
  [string] $LogDir = (Join-Path $env:TEMP "freefall-msi-tray")
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

if (-not (Test-Path -LiteralPath $Msi)) { throw "MSI not found: $Msi" }
$Msi = (Resolve-Path -LiteralPath $Msi).Path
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

$Install = Join-Path $env:ProgramFiles "Freefall"
$TrayExe = Join-Path $Install "bin\freefall-tray.exe"
$CliExe = Join-Path $Install "bin\freefall-windows.exe"
$UiPage = Join-Path $Install "bin\ui\index.html"
$UiAssets = Join-Path $Install "bin\ui\assets"
$Font = Join-Path $Install "bin\fonts\Inter-Regular.otf"
$Python = Join-Path $Install "brain\python\python.exe"
$BrainCmd = Join-Path $Install "freefall-brain.cmd"
$Shortcut = Join-Path $env:ProgramData "Microsoft\Windows\Start Menu\Programs\Freefall.lnk"
$LocalApp = Join-Path $env:LOCALAPPDATA "Freefall"
$Settings = Join-Path $LocalApp "settings.ini"

$Installed = $false
$AppPid = $null
$BrainPid = $null
$External = $null
$OldKeys = @{}
$EnvNames = @("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
              "FREEFALL_FAKE_CHUNK_MS", "FREEFALL_DATA_DIR", "FREEFALL_UI_THEME",
              "FREEFALL_UI_BROWSER_ARGS")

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

function Invoke-PageClickLike([string] $Kind, [string] $Text) {
  $js = "(() => { const b = Array.from(document.querySelectorAll('button')).find(x => (x.textContent || '').includes(" +
    (Get-JsString $Text) + ")); if (!b) return 'missing'; b.click(); return 'clicked'; })()"
  $got = [string](Get-JsValueRetry $Kind $js)
  if ($got -ne "clicked") { throw "no button containing '$Text' was found in the $Kind page (got '$got')" }
}

function Test-PageButton([string] $Kind, [string] $Text, [string] $State) {
  $js = "(() => { const b = Array.from(document.querySelectorAll('button')).find(x => (x.textContent || '').trim() === " +
    (Get-JsString $Text) + "); if (!b) return 'missing'; return b.disabled ? 'disabled' : 'enabled'; })()"
  $got = [string](Get-JsValueRetry $Kind $js)
  if ($got -ne $State) { throw "button '$Text' in the $Kind page is '$got', expected '$State'" }
}

# The shortcut recorders in the setup pages: what a recorder shows, the note
# that refuses a shortcut, what is read out for it, and the buttons that
# change, cancel or remove the shortcuts.
function Get-ShortcutKbd([string] $Id) {
  $js = "(() => { const r = document.getElementById(" + (Get-JsString $Id) +
    "); if (!r) return 'missing'; const k = r.querySelector('kbd'); return k ? k.textContent : 'no-kbd'; })()"
  return [string](Get-JsValueRetry "onboarding" $js)
}

function Get-ShortcutAlert([string] $Id) {
  $js = "(() => { const r = document.getElementById(" + (Get-JsString $Id) +
    "); if (!r) return 'missing'; const a = r.querySelector('[role=alert]'); return a ? a.textContent : ''; })()"
  return [string](Get-JsValueRetry "onboarding" $js)
}

function Get-ShortcutWords([string] $Id) {
  $js = "(() => { const r = document.getElementById(" + (Get-JsString $Id) +
    "); if (!r) return 'missing'; const s = r.querySelector('span.sr-only[aria-label]'); return s ? s.getAttribute('aria-label') : 'none'; })()"
  return [string](Get-JsValueRetry "onboarding" $js)
}

function Get-ShortcutButtonCounts {
  $js = '(() => { const t = Array.from(document.querySelectorAll(''button'')); const change = t.filter(b => (b.getAttribute(''aria-label'') || '''').startsWith(''Change '')).length; const remove = t.filter(b => (b.getAttribute(''aria-label'') || '''').startsWith(''Remove '')).length; return change + '':'' + remove; })()'
  return [string](Get-JsValueRetry "onboarding" $js)
}

function Invoke-AriaClick([string] $Kind, [string] $Aria) {
  $js = "(() => { const b = Array.from(document.querySelectorAll('button')).find(x => x.getAttribute('aria-label') === " +
    (Get-JsString $Aria) + "); if (!b) return 'missing'; if (b.disabled) return 'disabled'; b.click(); return 'clicked'; })()"
  $got = [string](Get-JsValueRetry $Kind $js)
  if ($got -ne "clicked") { throw "button '$Aria' was not clicked in the $Kind page (got '$got')" }
}

# A keydown on the page, as a recorder listens for it: the key with the
# modifiers pressed while recording (ctrlKey, altKey, shiftKey, metaKey).
function Send-RecorderKeys([string] $Key, [string] $Code, [string[]] $Mods = @()) {
  $fields = @()
  $fields += "key: " + (Get-JsString $Key)
  $fields += "code: " + (Get-JsString $Code)
  $fields += "bubbles: true"
  $fields += "cancelable: true"
  foreach ($m in $Mods) { $fields += "${m}: true" }
  $init = "{ " + ($fields -join ", ") + " }"
  $js = "(() => { window.dispatchEvent(new KeyboardEvent('keydown', $init)); return 'sent'; })()"
  $got = [string](Get-JsValueRetry "onboarding" $js)
  if ($got -ne "sent") { throw "the recorder keys '$Key' could not be sent (got '$got')" }
}

function Test-LiveToggle {
  $js = '(() => { const b = document.querySelector(''button[aria-label="Live mode"]''); if (!b) return ''missing''; return (b.getAttribute(''aria-checked'') === ''true'' ? ''on'' : ''off'') + (b.disabled ? ''-disabled'' : ''-enabled''); })()'
  return [string](Get-JsValueRetry "ask" $js)
}

function Click-LiveToggle {
  $js = '(() => { const b = document.querySelector(''button[aria-label="Live mode"]''); if (!b) return ''missing''; if (b.disabled) return ''disabled''; b.click(); return ''clicked''; })()'
  $got = [string](Get-JsValueRetry "ask" $js)
  if ($got -ne "clicked") { throw "the Live switch could not be clicked in the Ask page (got '$got')" }
}

function Click-Disclosure {
  $js = '(() => { const b = document.querySelector(''button[role="checkbox"]''); if (!b) return ''missing''; b.click(); return ''clicked''; })()'
  $got = [string](Get-JsValueRetry "onboarding" $js)
  if ($got -ne "clicked") { throw "the disclosure checkbox was not found in the onboarding page (got '$got')" }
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

function Test-Port([int] $Port) {
  $client = New-Object System.Net.Sockets.TcpClient
  try {
    $ar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
    if (-not $ar.AsyncWaitHandle.WaitOne(250, $false)) { return $false }
    $client.EndConnect($ar)
    return $true
  } catch {
    return $false
  } finally {
    $client.Close()
  }
}

function Wait-Port([int] $Port, [int] $Seconds = 30) {
  Wait-Until { Test-Port $Port } "port $Port" $Seconds | Out-Null
}

function Wait-NoPort([int] $Port, [int] $Seconds = 20) {
  Wait-Until { if (-not (Test-Port $Port)) { $true } else { $false } } "port $Port to close" $Seconds | Out-Null
}

function Wait-ProcessExit([int] $Id, [int] $Seconds = 20) {
  $deadline = (Get-Date).AddSeconds($Seconds)
  while ((Get-Date) -lt $deadline) {
    if (-not (Get-Process -Id $Id -ErrorAction SilentlyContinue)) { return }
    Start-Sleep -Milliseconds 100
  }
  throw "process $Id did not exit"
}

function Get-BrainChildren([int] $ParentPid) {
  return @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object {
      $_.ParentProcessId -eq $ParentPid -and
      $_.CommandLine -like "*freefall.cli serve*"
    })
}

function Get-Children([int] $ParentPid, [string] $Name) {
  $all = @(Get-CimInstance Win32_Process -Filter "Name='$Name'")
  $frontier = @($ParentPid)
  $found = @()
  while ($frontier.Count -gt 0) {
    $next = @()
    foreach ($p in $frontier) {
      foreach ($c in $all) {
        if ([int]$c.ParentProcessId -eq [int]$p) {
          $found += $c
          $next += [int]$c.ProcessId
        }
      }
    }
    $frontier = $next
  }
  return $found
}

function Assert-LoopbackOnly([int] $ProcessId, [string] $What) {
  $conns = @(Get-NetTCPConnection -OwningProcess $ProcessId -ErrorAction SilentlyContinue)
  foreach ($c in $conns) {
    $remote = [string]$c.RemoteAddress
    if ($remote -and $remote -notin @("0.0.0.0", "::", "127.0.0.1", "::1")) {
      throw "$What opened a non-loopback connection to $remote"
    }
  }
}

function Assert-WebViewLoopback([int] $TrayPid) {
  foreach ($p in @(Get-Children $TrayPid "msedgewebview2.exe")) {
    Assert-LoopbackOnly ([int]$p.ProcessId) "the page (WebView2)"
  }
}

try {
  if (Test-Path -LiteralPath $Install) { throw "not a clean install: $Install already exists" }
  if (Test-Path -LiteralPath $Shortcut) { throw "not a clean install: $Shortcut already exists" }
  if (Test-Path -LiteralPath $LocalApp) { Remove-Item -LiteralPath $LocalApp -Recurse -Force }
  foreach ($k in $EnvNames) {
    $OldKeys[$k] = [Environment]::GetEnvironmentVariable($k)
  }

  Write-Host "1/8 clean x64 MSI install"
  $installLog = Join-Path $LogDir "install.log"
  $p = Start-Process msiexec.exe -Wait -PassThru -ArgumentList "/i `"$Msi`" /qn /norestart /l*v `"$installLog`""
  if ($p.ExitCode -ne 0) { throw "msiexec /i failed with $($p.ExitCode); see $installLog" }
  $Installed = $true
  foreach ($path in @($TrayExe, $CliExe, $UiPage, $UiAssets, $Font, $Python, $BrainCmd, $Shortcut)) {
    if (-not (Test-Path -LiteralPath $path)) { throw "install is missing $path" }
  }
  $shell = New-Object -ComObject WScript.Shell
  $lnk = $shell.CreateShortcut($Shortcut)
  if ([IO.Path]::GetFullPath($lnk.TargetPath) -ne [IO.Path]::GetFullPath($TrayExe)) {
    throw "Start menu shortcut targets '$($lnk.TargetPath)', expected '$TrayExe'"
  }
  if (([string]$lnk.Arguments).Trim() -ne "") {
    throw "Start menu shortcut has unexpected arguments: $($lnk.Arguments)"
  }

  # A dummy key proves Demo does not use it; a delay makes Stop/Retry testable.
  $env:OPENAI_API_KEY = "sk-freefall-msi-test-not-a-real-key"
  $env:FREEFALL_FAKE_CHUNK_MS = "70"
  # The pages' loopback debugging port for this proof run.
  $env:FREEFALL_UI_BROWSER_ARGS = "--remote-debugging-port=$CdpPort"

  Write-Host "2/8 Start menu launches the tray app and first run explains sharing"
  Start-Process -FilePath $Shortcut | Out-Null
  $onboard = Wait-Window "Welcome to Freefall" 40
  $agent = Get-TextWhen "onboarding" "Signed in on this PC" 40
  foreach ($needle in @("Signed in on this PC", "Safety checker", "Work through MCP",
                        "Just looking? Use the Demo model", "Whole screen", "Shares display 1",
                        "Input mode", "Plans every step and posts nothing", "Pointer speed",
                        "Ask before acting: On", "Drawing",
                        "Let Freefall draw on my screen: On", "Let the model see its drawings: On")) {
    if ($agent -notlike "*$needle*") { throw "the Agent page is missing: $needle" }
  }
  # Drive stays off until Allow Drive mode is turned on (opt-in), and the
  # prompt toggle is on by default with its countdown.
  Write-Host "  input mode picker: Drive waits for Allow Drive mode"
  Test-PageButton "onboarding" "Drive" "disabled"
  Test-PageButton "onboarding" "Allow Drive mode: Off" "enabled"
  Invoke-PageClick "onboarding" "Allow Drive mode: Off"
  Test-PageButton "onboarding" "Drive" "enabled"
  Invoke-PageClick "onboarding" "Allow Drive mode: On"
  Test-PageButton "onboarding" "Drive" "disabled"
  # Drawing and its visibility are on by default; turning drawing off disables
  # the visibility toggle, and turning it back on enables it again.
  Write-Host "  drawing toggles: drawings and their visibility"
  Test-PageButton "onboarding" "Let Freefall draw on my screen: On" "enabled"
  Test-PageButton "onboarding" "Let the model see its drawings: On" "enabled"
  Invoke-PageClick "onboarding" "Let Freefall draw on my screen: On"
  Test-PageButton "onboarding" "Let Freefall draw on my screen: Off" "enabled"
  Test-PageButton "onboarding" "Let the model see its drawings: On" "disabled"
  Invoke-PageClick "onboarding" "Let Freefall draw on my screen: Off"
  Test-PageButton "onboarding" "Let the model see its drawings: On" "enabled"
  Write-Host "  sharing and disclosure gate"
  # The model picker names who receives data with the default model, and the
  # disclosure gates Continue until it is accepted.
  Invoke-PageClickLike "onboarding" "Configure manually"
  Get-TextWhen "onboarding" "Data goes to OpenRouter" 40 | Out-Null
  Invoke-PageClick "onboarding" "What is sent"
  $explain = Get-TextWhen "onboarding" "Nothing is captured or sent" 40
  foreach ($needle in @("What Freefall shares", "Nothing is captured or sent", "no key, no network",
                        "dry-runs one request", "clicks or types nothing", "Quit stops the brain")) {
    if ($explain -notlike "*$needle*") { throw "first-run explanation is missing: $needle" }
  }
  Test-PageButton "onboarding" "Continue" "disabled"
  Click-Disclosure
  Get-TextWhen "onboarding" "You agreed: Freefall may send to OpenRouter." 20 | Out-Null
  Test-PageButton "onboarding" "Continue" "enabled"
  # Memory, per-app notes and shortcuts live in the setup pages: memory is on
  # by default, inspectable and clearable, and notes are listed for one app.
  $setupText = Wait-Until {
    $t = Get-PageText "onboarding"
    if ($t -like "*Remember my recent tasks and preferences: On*" -and
        $t -like "*Notes for one app*" -and $t -like "*Add note*") { $t } else { $null }
  } "the Memory and per-app notes sections" 30
  foreach ($needle in @("Memory is on by default", "Remember my recent tasks and preferences: On",
                        "Nothing remembered yet.", "Clear memory", "Notes for one app",
                        "No app notes yet.", "Add note", "Choose a running app")) {
    if ($setupText -notlike "*$needle*") { throw "the What is sent page is missing: $needle" }
  }

  # The Permissions and Voice steps follow; spoken replies stay off by default.
  Invoke-PageClick "onboarding" "Permissions"
  $perms = Get-TextWhen "onboarding" "Screen capture" 30
  foreach ($needle in @("Input injection", "Microphone")) {
    if ($perms -notlike "*$needle*") { throw "the Permissions page is missing: $needle" }
  }
  Invoke-PageClick "onboarding" "Voice"
  $voice = Get-TextWhen "onboarding" "Also speak replies" 30
  if ($voice -notlike "*Off by default*") { throw "spoken replies are not off by default: $voice" }
  foreach ($needle in @("Hold to talk", "Ctrl+Space", "Ctrl+Shift+Space", "Microphone", "System default",
                        "Speech to text", "Parakeet v3", "Recommended", "670 MB", "Whisper Small",
                        "Whisper Turbo", "Whisper on this PC", "Cloud", "Gemini Live", "OpenAI Realtime",
                        "Streams your voice and screen", "Push to talk (hold)", "Open the command box",
                        "Win+Shift+Space", "Stop everything", "Esc Esc", "Also stop with")) {
    if ($voice -notlike "*$needle*") { throw "the Voice page is missing: $needle" }
  }
  if ($voice -like "*Play a test reply*") { throw "the test reply is offered while spoken replies are off" }
  Test-PageButton "onboarding" "Open microphone settings" "enabled"
  # The shortcut recorders can be changed (Esc cancels, a shortcut Windows or
  # Freefall already uses is refused with the reason) and open/stop can be
  # removed. Talk, open and stop each have Change; only a shortcut that has
  # keys can be removed, so only open (on by default) has Remove.
  $voiceButtons = Wait-Until {
    $got = Get-ShortcutButtonCounts
    if ($got -like "3:*") { $got } else { $null }
  } "the shortcut recorders to show Change and Remove buttons" 30
  if ($voiceButtons -notlike "3:1") { throw "the shortcut recorders are missing buttons: $voiceButtons" }
  if ((Get-ShortcutKbd "talk-shortcut") -ne "Ctrl+Space") { throw "the talk shortcut is $(Get-ShortcutKbd "talk-shortcut")" }
  if ((Get-ShortcutKbd "open-shortcut") -ne "Win+Shift+Space") { throw "the open shortcut is $(Get-ShortcutKbd "open-shortcut")" }
  if ((Get-ShortcutKbd "stop-shortcut") -ne "None") { throw "the stop shortcut is $(Get-ShortcutKbd "stop-shortcut")" }
  if ((Get-ShortcutWords "open-shortcut") -ne "Open the command box shortcut: Windows, Shift and Space") {
    throw "the open shortcut is read out as $(Get-ShortcutWords "open-shortcut")"
  }
  # Change waits for the keys; Esc cancels without changing the shortcut.
  Invoke-AriaClick "onboarding" "Change Push to talk (hold)"
  Wait-Until { if ((Get-ShortcutKbd "talk-shortcut") -like "Press keys*") { $true } else { $null } } "the talk recorder to wait for keys" 10 | Out-Null
  Send-RecorderKeys "Escape" "Escape"
  Wait-Until { if ((Get-ShortcutKbd "talk-shortcut") -eq "Ctrl+Space") { $true } else { $null } } "the talk recorder to cancel on Esc" 10 | Out-Null
  # A shortcut the talk key already uses is refused with its reason and the
  # stop shortcut stays as it was.
  Invoke-AriaClick "onboarding" "Change Also stop with"
  Wait-Until { if ((Get-ShortcutKbd "stop-shortcut") -like "Press keys*") { $true } else { $null } } "the stop recorder to wait for keys" 10 | Out-Null
  Send-RecorderKeys " " "Space" @("ctrlKey")
  Wait-Until {
    $a = Get-ShortcutAlert "stop-shortcut"
    if ($a -like "*Ctrl+Space is already a Freefall shortcut*") { $a } else { $null }
  } "the stop recorder to refuse Ctrl+Space" 10 | Out-Null
  if ((Get-ShortcutKbd "stop-shortcut") -ne "None") { throw "a refused key changed the stop shortcut: $(Get-ShortcutKbd "stop-shortcut")" }
  # Ctrl+Alt+F9 is free: stop takes it, can be removed, and removing it
  # leaves None again.
  Invoke-AriaClick "onboarding" "Change Also stop with"
  Wait-Until { if ((Get-ShortcutKbd "stop-shortcut") -like "Press keys*") { $true } else { $null } } "the stop recorder to wait for keys" 10 | Out-Null
  Send-RecorderKeys "F9" "F9" @("ctrlKey", "altKey")
  Wait-Until { if ((Get-ShortcutKbd "stop-shortcut") -eq "Ctrl+Alt+F9") { $true } else { $null } } "the stop recorder to take Ctrl+Alt+F9" 10 | Out-Null
  if ((Get-ShortcutAlert "stop-shortcut") -ne "") { throw "the stop recorder still says $(Get-ShortcutAlert "stop-shortcut")" }
  Wait-Until { if ((Get-ShortcutButtonCounts) -eq "3:2") { $true } else { $null } } "the stop recorder to offer Remove" 5 | Out-Null
  Invoke-AriaClick "onboarding" "Remove Also stop with shortcut"
  Wait-Until { if ((Get-ShortcutKbd "stop-shortcut") -eq "None") { $true } else { $null } } "the stop recorder to clear" 5 | Out-Null
  Wait-Until { if ((Get-ShortcutButtonCounts) -eq "3:1") { $true } else { $null } } "the stop recorder to lose Remove" 5 | Out-Null
  # Removing open turns it off; recording Win+Shift+Space brings it back.
  Invoke-AriaClick "onboarding" "Remove Open the command box shortcut"
  Wait-Until { if ((Get-ShortcutKbd "open-shortcut") -eq "None") { $true } else { $null } } "the open recorder to clear" 5 | Out-Null
  if ((Get-ShortcutWords "open-shortcut") -ne "Open the command box shortcut: None") {
    throw "the removed open shortcut is read out as $(Get-ShortcutWords "open-shortcut")"
  }
  Wait-Until { if ((Get-ShortcutButtonCounts) -eq "3:0") { $true } else { $null } } "the open recorder to lose Remove" 5 | Out-Null
  Invoke-AriaClick "onboarding" "Change Open the command box"
  Wait-Until { if ((Get-ShortcutKbd "open-shortcut") -like "Press keys*") { $true } else { $null } } "the open recorder to wait for keys" 10 | Out-Null
  Send-RecorderKeys " " "Space" @("metaKey", "shiftKey")
  Wait-Until { if ((Get-ShortcutKbd "open-shortcut") -eq "Win+Shift+Space") { $true } else { $null } } "the open recorder to take Win+Shift+Space" 10 | Out-Null
  if ((Get-ShortcutWords "open-shortcut") -ne "Open the command box shortcut: Windows, Shift and Space") {
    throw "the open shortcut is read out as $(Get-ShortcutWords "open-shortcut")"
  }
  Wait-Until { if ((Get-ShortcutButtonCounts) -eq "3:1") { $true } else { $null } } "the open recorder to offer Remove again" 5 | Out-Null
  # The on-device models come from the brain's speech-model status; each row
  # shows what is on disk (Download when it is missing, Remove when ready).
  $modelsText = Wait-Until {
    $t = Get-PageText "onboarding"
    if ($t -like "*Parakeet v3*" -and ($t -like "*Download*" -or $t -like "*Try again*" -or
        $t -like "*Remove*" -or $t -like "*In use*")) { $t } else { $null }
  } "the on-device speech models to show their state" 30
  if ($modelsText -notlike "*Whisper on this PC*" -or $modelsText -notlike "*Cloud*") {
    throw "the Voice page lost its speech-to-text choices"
  }
  Write-Host "  Voice: hold-to-talk, microphone, speech models and spoken replies"
  Invoke-PageClickLike "onboarding" "Also speak replies"
  $speaking = Get-TextWhen "onboarding" "Play a test reply" 20
  foreach ($needle in @("On this PC", "OpenAI", "Play a test reply",
                        "Spoken on this PC. Nothing leaves it.")) {
    if ($speaking -notlike "*$needle*") { throw "the spoken-reply options are missing: $needle" }
  }
  Invoke-PageClick "onboarding" "Play a test reply"
  Invoke-PageClick "onboarding" "OpenAI"
  $cloudVoice = Get-TextWhen "onboarding" "Alloy" 20
  if ($cloudVoice -notlike "*Shimmer*") { throw "the cloud reply voices are missing: $cloudVoice" }
  if ($cloudVoice -notlike "*speaks on this PC*" -and $cloudVoice -notlike "*goes to OpenAI*") {
    throw "the cloud reply voice note is missing: $cloudVoice"
  }
  Invoke-PageClick "onboarding" "On this PC"
  Invoke-PageClickLike "onboarding" "Also speak replies"
  Wait-Until { if ((Get-PageText "onboarding") -notlike "*Play a test reply*") { $true } else { $false } } "spoken replies to turn off again" 20 | Out-Null
  Invoke-PageClick "onboarding" "What is sent"

  # Another model means another recipient: Continue waits for a new acceptance
  # and the page says who is new.
  Invoke-PageClick "onboarding" "Agent"
  Invoke-PageClick "onboarding" "OpenAI"
  Invoke-PageClick "onboarding" "What is sent"
  Get-TextWhen "onboarding" "New since you last agreed: OpenAI." 40 | Out-Null
  Test-PageButton "onboarding" "Continue" "disabled"
  Click-Disclosure
  Get-TextWhen "onboarding" "You agreed: Freefall may send to OpenAI." 20 | Out-Null
  Test-PageButton "onboarding" "Continue" "enabled"

  Write-Host "3/8 Demo needs no key or network and posts no input"
  Invoke-PageClick "onboarding" "Try Demo"
  Wait-No-Window "Welcome to Freefall"
  $app = Wait-Until { @(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue) | Select-Object -First 1 } "the tray process"
  $AppPid = $app.Id
  $brain = Wait-Until {
    $children = @(Get-BrainChildren $AppPid)
    foreach ($c in $children) {
      if ($c.CommandLine -like "*--provider fake:demo*" -and $c.CommandLine -like "*--decider fake*" -and
          $c.CommandLine -like "*--stt fake:*" -and $c.CommandLine -like "*--host 127.0.0.1*") { $c }
    }
  } "the app's Demo brain child" 40
  $BrainPid = [int]$brain.ProcessId
  Assert-LoopbackOnly $AppPid "the tray app"
  Assert-LoopbackOnly $BrainPid "the Demo brain"
  Assert-WebViewLoopback $AppPid

  Write-Host "4/8 one instance per user; typed Ask and Status"
  $second = Start-Process -FilePath $TrayExe -PassThru -Wait
  if ($second.ExitCode -ne 0) { throw "the second launch failed with $($second.ExitCode)" }
  if (@(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue).Count -ne 1) {
    throw "a second freefall-tray process is running"
  }
  $ask = Wait-Window "Ask Freefall"
  $demoText = Get-TextWhen "ask" "This is a dry run" 40
  if ($demoText -notlike "*Mode: Demo (no key, no network; dry run)*") { throw "Demo mode is not shown: $demoText" }
  if ($demoText -notlike "*Brain: started by Freefall*") { throw "Demo brain is not owned: $demoText" }
  if ($demoText -notlike "*Status: Done*") { throw "Demo did not finish: $demoText" }
  if ($demoText -notlike "*Sharing: Stays on this PC*") { throw "Demo lost its sharing scope: $demoText" }
  if ($demoText -notlike "*Microphone: off*") { throw "Demo lost the microphone state: $demoText" }
  Write-Host "  Recent tasks and History: steps, clocks, Replay in Dry-run and Copy log"
  $withRecent = Wait-Until {
    $t = Get-PageText "ask"
    if ($t -like "*Recent*" -and $t -like "*Find the most obvious button*" -and
        $t -notlike "*Nothing yet. Ask for something above.*") { $t } else { $null }
  } "the Ask page to show the finished Demo task in Recent" 40
  Test-PageButton "ask" "History" "enabled"
  Post-TrayCommand 1008
  $histWin = Wait-Window "Freefall history" 30
  $histText = Get-TextWhen "history" "Replay in Dry-run" 40
  foreach ($needle in @("History", "Today", "Copy log", "Replay in Dry-run",
                        "See", "Send", "Think", "Act", "App", "Check")) {
    if ($histText -notlike "*$needle*") { throw "the History window is missing: $needle" }
  }
  if ($histText -notlike "*Find the most obvious button*") { throw "the History window is missing the Demo task: $histText" }
  # The search field is named for a screen reader and says what it is for.
  $search = [string](Get-JsValueRetry "history" '(() => { const i = document.querySelector(''input[aria-label="Search tasks"]''); if (!i) return ''missing''; return (i.getAttribute(''placeholder'') || '''') + ''|'' + (i.getAttribute(''aria-label'') || ''''); })()')
  if ($search -ne "Search tasks|Search tasks") { throw "the History window's search field is '$search'" }
  Test-PageButton "history" "Replay in Dry-run" "enabled"
  Test-PageButton "history" "Copy log" "enabled"
  Invoke-PageClick "history" "Close"
  Wait-No-Window "Freefall history"
  if (-not $withRecent) { throw "the Recent list did not show the Demo task" }

  Write-Host "  Live preview: visible mic and sharing, turn on, off and on again"
  $liveOff = Get-TextWhen "ask" "Talk while it watches and acts" 20
  if ($liveOff -notlike "*Live*") { throw "Ask is missing the Live preview row: $liveOff" }
  if ((Test-LiveToggle) -ne "off-enabled") { throw "the Live switch is $(Test-LiveToggle) before turning it on" }
  Click-LiveToggle
  $liveOn = Wait-Until {
    $t = Get-PageText "ask"
    if ($t -like "*Mic on*" -and $t -like "*fixture*1 fps*" -and $t -like "*Microphone: on (Live)*") { $t } else { $null }
  } "Live to show its microphone on" 40
  if ($liveOn -notlike "*Sharing: Stays on this PC*") { throw "Live lost the sharing state: $liveOn" }
  Click-LiveToggle
  $liveStopped = Wait-Until {
    $t = Get-PageText "ask"
    if ($t -like "*Talk while it watches and acts*" -and $t -notlike "*Mic on*" -and $t -like "*Microphone: off*") { $t } else { $null }
  } "Live to turn off and close the microphone" 30
  if ((Test-LiveToggle) -ne "off-enabled") { throw "the Live switch is $(Test-LiveToggle) after turning it off" }
  Click-LiveToggle
  $liveAgain = Wait-Until {
    $t = Get-PageText "ask"
    if ($t -like "*Mic on*" -and $t -like "*fixture*1 fps*" -and $t -like "*Microphone: on (Live)*") { $t } else { $null }
  } "Live to reconnect" 40
  Click-LiveToggle
  Wait-Until {
    $t = Get-PageText "ask"
    if ($t -like "*Talk while it watches and acts*" -and $t -notlike "*Mic on*" -and $t -like "*Microphone: off*") { $true } else { $false }
  } "Live to turn off again" 30 | Out-Null

  Post-TrayCommand 1002
  $statusWin = Wait-Window "Freefall status"
  $statusText = Get-TextWhen "status" "Mode: Demo (no key, no network; dry run)" 40
  if ($statusText -notlike "*Brain: started by Freefall*") { throw "Status lost the brain owner: $statusText" }
  if ($statusText -notlike "*Sharing: Stays on this PC*") { throw "Status lost the sharing scope: $statusText" }
  Invoke-PageClick "status" "Close"
  Wait-No-Window "Freefall status"

  Write-Host "5/8 typed Ask, Stop, Retry"
  Set-AskText "show me a dry run"
  Invoke-PageClick "ask" "Ask"
  Start-Sleep -Milliseconds 700
  Post-TrayCommand 1004
  $stopped = Get-TextWhen "ask" "Status: Stopped" 20
  if ($stopped -notlike "*Last request: show me a dry run*") { throw "Stop lost the request: $stopped" }
  if (-not (Get-Process -Id $BrainPid -ErrorAction SilentlyContinue)) { throw "Stop killed the brain child" }

  Post-TrayCommand 1003
  $retried = Get-TextWhen "ask" "Status: Done" 40
  if ($retried -notlike "*Last request: show me a dry run*") { throw "Retry did not resend: $retried" }

  Write-Host "6/8 Quit stops only the child brain"
  Post-TrayCommand 1005
  Wait-ProcessExit $AppPid 20
  $deadline = (Get-Date).AddSeconds(10)
  while ((Get-Process -Id $BrainPid -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 100
  }
  if (Get-Process -Id $BrainPid -ErrorAction SilentlyContinue) { throw "Quit left the brain child running" }
  if (@(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue).Count -ne 0) {
    throw "Quit left the tray app running"
  }
  Wait-NoPort $CdpPort 20

  Write-Host "7/8 a separately started brain is used but never owned; the CLI still works"
  if (Test-Port 8765) { throw "port 8765 is already in use before the external brain starts" }
  $env:FREEFALL_FAKE_CHUNK_MS = "0"
  $env:FREEFALL_DATA_DIR = (Join-Path $LogDir "external-brain")
  $brainArgs = @("-B", "-m", "freefall.cli", "serve", "--host", "127.0.0.1", "--port", "8765",
                 "--provider", "fake:demo", "--decider", "fake", "--stt", "fake:")
  $External = Start-Process -FilePath $Python -ArgumentList $brainArgs -WorkingDirectory $Install -PassThru -WindowStyle Hidden
  Wait-Port 8765 30
  if ($External.HasExited) { throw "the external brain exited with $($External.ExitCode)" }
  New-Item -ItemType Directory -Force -Path $LocalApp | Out-Null
  Set-Content -LiteralPath $Settings -Value @("onboarded=1", "demo=0") -Encoding ASCII

  Start-Process -FilePath $Shortcut | Out-Null
  $app2 = Wait-Until { @(Get-Process -Name "freefall-tray" -ErrorAction SilentlyContinue) | Select-Object -First 1 } "the tray app using the external brain" 30
  $AppPid = $app2.Id
  $second2 = Start-Process -FilePath $TrayExe -PassThru -Wait
  if ($second2.ExitCode -ne 0) { throw "the second launch failed with $($second2.ExitCode)" }
  $ask2 = Wait-Window "Ask Freefall"
  $externalText = Get-TextWhen "ask" "already running (not managed by Freefall)" 40
  if ($externalText -notlike "*Status: Ready*") { throw "the app did not become ready: $externalText" }
  if (@(Get-BrainChildren $AppPid).Count -ne 0) { throw "the app started a second brain beside the external one" }

  $cliOut = & $CliExe --fake --text "scroll down" 2>&1 | Out-String
  if ($LASTEXITCODE -ne 0) { throw "the installed CLI failed with $($LASTEXITCODE): $cliOut" }
  if ($cliOut -notlike "*session*" -or $cliOut -notlike "*ok=true*") { throw "CLI output is unexpected: $cliOut" }

  Post-TrayCommand 1005
  Wait-ProcessExit $AppPid 20
  if (-not (Get-Process -Id $External.Id -ErrorAction SilentlyContinue)) {
    throw "Quit stopped the separately started brain"
  }
  Stop-Process -Id $External.Id -Force
  Wait-ProcessExit $External.Id 10
  $External = $null
  Wait-NoPort $CdpPort 20

  Write-Host "8/8 clean uninstall"
  $uninstallLog = Join-Path $LogDir "uninstall.log"
  $u = Start-Process msiexec.exe -Wait -PassThru -ArgumentList "/x `"$Msi`" /qn /norestart /l*v `"$uninstallLog`""
  if ($u.ExitCode -ne 0) { throw "msiexec /x failed with $($u.ExitCode); see $uninstallLog" }
  $Installed = $false
  if (Test-Path -LiteralPath $TrayExe) { throw "uninstall left $TrayExe" }
  if (Test-Path -LiteralPath $Shortcut) { throw "uninstall left $Shortcut" }
  Write-Host "PASS: clean MSI install, Start menu tray, first-run Demo, Ask, Status, Stop, Retry, Quit, external brain and CLI"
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
  if ($BrainPid -and (Get-Process -Id $BrainPid -ErrorAction SilentlyContinue)) {
    Stop-Process -Id $BrainPid -Force -ErrorAction SilentlyContinue
  }
  if ($External -and (Get-Process -Id $External.Id -ErrorAction SilentlyContinue)) {
    Stop-Process -Id $External.Id -Force -ErrorAction SilentlyContinue
  }
  if ($Installed) {
    Start-Process msiexec.exe -Wait -PassThru -ArgumentList "/x `"$Msi`" /qn /norestart" | Out-Null
  }
}
