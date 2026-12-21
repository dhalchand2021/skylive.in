# Freefall for Windows

The Windows client: the shared Rust core (`../core`) plus real Windows
backends. One binary, `freefall-windows`, talks to the brain over the loopback
WebSocket like the macOS app does.

```
freefall-windows [--brain ws://127.0.0.1:8765/v1/session] [--text "..."]
                 [--mode dry-run|background|guide] [--private APP|pid:N] [--seconds N]
freefall-windows --fake ...      # fake backends, any OS: nothing captured or touched
```

Dry-run is the default. Full screen is the default capture scope; `--private
APP` (the executable name, e.g. `notepad`) binds the session to the topmost
running instance of that app (pid plus process creation time). `--private
pid:N` binds that exact process instead: two instances of one app, or an
executable the name does not match. To choose between copies with the same
name, pass the full executable path, for example `--private "D:\Apps\Editor.exe"`.
The directory must match the running image's path (either slash style, ignoring
ASCII case). If there is no match, the client stops without sharing another
copy. Use the full path as Windows reports it, since relative paths and aliases
are not resolved. Only the file name goes to the brain.

Background mode needs `--private APP`:
it only acts on the bound app, and a full-screen session binds none. The
client prints what it shares before the first frame, and Windows draws its
yellow capture border around it while the run lasts. `--private
WindowsTerminal` is refused: its tabs can hold other programs, so the agent
could see or type into the wrong one. Start a shell in a console window of
its own (`conhost.exe powershell`) and name the shell. Esc twice stops
everything.

Command results and replies go to stdout. The exit status is 0 when the task
is done, when you stopped it with Esc twice, or when there was no `--text`
(a connection check); 1 when the brain stopped the task, `--seconds` ran out
first, the input monitor stopped (so Esc twice could no longer be heard) or the
run failed (no brain, for one), with the reason on stderr; 2 for bad arguments, including a blank
`--text`. The Linux client (`freefall-linux`) shares this runner.

If every build script fails on Windows with `LNK1104: cannot open file
...build_script_build-*.exe`, the checkout path is too long: files under
`clients\target` add about 130 characters, and the linker cannot open paths
over 260. Clone to a shorter path, or point Cargo at a short folder for the
session:

```powershell
$env:CARGO_TARGET_DIR = "C:\ft"
```

## The app (`freefall-app`)

`freefall-app.exe` is the Windows counterpart of the macOS menu-bar app,
drawn to look the same (the Mac design tokens in `src/ui/theme.rs`):

- a tray icon (the Drop, in its state's colour). Click it, or press
  Ctrl+Space, for the command popover: ask field, Live toggle, Dry-run /
  Background / Drive / Guide, the task running now with its steps and Stop,
  the latest answer (with Copy and Insert), update banner, and Recent. Where
  a Chinese, Japanese or Korean input method uses Ctrl+Space, the app takes
  Ctrl+Alt+Space and says so.
- the companion: the Drop beside the pointer, with real microphone audio
  rings while listening, its label pill and stop button while a task runs,
  spoken reply speech bubbles, and interactive confirmation pills
  (`ConfirmPill` with countdown ring, hover pause, Cancel / Do it now, and
  Enter/Esc shortcuts). Tray menu > Show the companion turns it off.
- on-screen drawing overlay: per-display transparent Direct2D overlay
  supporting all 15 draw shapes (`box`, `highlight`, `circle`, `ellipse`,
  `arrow`, `line`, `stroke`, `pen`, `marker`, `step`, `label`, `card`,
  `answer`, `erase`, `clear`), click-to-dismiss, `AnswerCard` Copy/Close,
  and single-Esc clearing with `draw.event` feedback.
- the first-run window (1:1 parity with macOS's 7-screen / 6-step onboarding):
  Welcome screen, then 1 of 6 Model (2×2 cards for ChatGPT plan, OpenAI key,
  Other providers, Fully local, plus Demo model), 2 of 6 What is sent (data
  disclosure + Whole screen / Private mode: one app picker), 3 of 6
  Permissions (Accessibility, Screen Recording, Microphone with live status
  and Windows Settings links), 4 of 6 Voice (hold-to-talk shortcut,
  on-device vs cloud speech-to-text, speak replies toggle), 5 of 6 Modes
  (Dry-run, Background, Drive, Guide), and 6 of 6 First try (interactive
  Practice: Directory demo, Open at login, Memory toggle, global shortcut).
  Skip never passes the disclosure, and nothing is sent before "I understand"
  covers every company that would receive data. Switching to a model whose
  company was not agreed to asks again in the popover.
- voice: 24 kHz mono PCM16LE microphone capture (hold-to-talk shortcut and
  always-on Live mode), streaming 24 kHz `VoiceOut` playback, spoken replies
  via on-device Windows SAPI5 or OpenAI streaming TTS, and on-device
  speech-to-text model management (`freefall speech-model`).
- Settings (all 7 macOS tabs, scrollable): General (launch at login,
  companion, language, memory viewer/clear, per-app notes), Voice
  (microphone, speech-to-text, on-device speech models, TTS engine/voice/speed,
  Live provider/model), Models (brain URL, provider/model, API keys in
  Windows Credential Manager, safety model, pointer lane), Safety (default
  mode, Drive consent, confirmation countdown, pointer takeover tolerance,
  cursor speed), Shortcuts (interactive shortcut recorder for Open, Talk,
  Live), Privacy (permissions, capture scope, private app picker, drawing
  visibility, disclosure), and About (version, update check, brain status,
  logs).
- History (tasks by day, live search bar, 6-stage latency bars per step,
  full-prompt Replay in Dry-run, Copy log).
- Chinese or English: the interface is in Chinese unless Settings >
  General > Interface language picks English. The switch takes effect at
  once in every window, the tray menu and its tooltip. Layouts are written
  in English (`src/ui`) and turned into the chosen language as they are
  drawn (`src/ui/i18n.rs`); what the user typed, names on screen and the
  brain's answers are shown as they are.

Each task runs the same session as the command line, with the same rules
(dry-run default, Esc twice, takeover, fail-closed confirmations, the mode
gate); the Stop button reads as Esc twice. Background mode binds the task to
the app that was in front when the popover opened (Private mode for that
app), and `open "Name"` / `copy X Y W H` work natively via Win32. Drive mode
activates once the user gives consent in Settings > Safety or the popover
prompt. Freefall's own windows are left out of every frame
(`WDA_EXCLUDEFROMCAPTURE`); the drawing overlay opts into capture only when
"Let the model see its own drawings" is on (`draw.visible`). If no brain
answers at a local brain URL, the app starts the bundled one
(`brain\python\python.exe` beside it) or a checkout's `.venv` above it, as
`serve --provider <vendor>:<model>`, with the selected model's key and the
OpenAI key (the safety check) in that process's environment only, and
`FREEFALL_EXIT_WITH_APP=1` so it quits with the app. A changed model or key
restarts it; a brain started outside the app keeps its own environment, and
Settings says so. The Demo model always runs as a dry run (or Guide). Its
log is `brain.log`; settings, memory and history are in `%APPDATA%\Freefall`
and `~/.freefall/memory.json`.

Platform note: the ChatGPT plan (`chatgpt:`) and "signed in on this PC" CLI
checks remain disabled on Windows until native Win32 ACL ownership vetting
is implemented in the Python brain (`providers/chatgpt.py`).

Layout, state and the session worker are OS-neutral (`src/ui/`), tested on
any OS; `src/win/gui/` draws them with Direct2D and DirectWrite.

## What each part does

| Part | Windows API | Decisions (tested on any OS) |
|---|---|---|
| Process identity, window list | `OpenProcess` + `GetProcessTimes` (exited processes refused), `EnumWindows`, `IsWindowVisible`, `IsIconic`, `DWMWA_CLOAKED`, `DWMWA_EXTENDED_FRAME_BOUNDS` | `winlist.rs` |
| Capture, full screen | Windows.Graphics.Capture monitor item, D3D11 staging readback, WIC JPEG | `frame.rs` (crop, downscale to 1920 wide) |
| Capture, Private mode | one capture item per top-level window of the target, composited on black; no window or a failed window capture means no frame; `Frame.owner` is the target | `frame.rs` (composite), `winlist.rs` (paint order) |
| Accessibility | `IUIAutomation`, `ElementFromHandleBuildCache` on the target's windows, one cache request (control view, subtree) | `uia.rs` (`to_ax`, rect mapping, re-locating an element) |
| Secure fields | `IsPassword` cached; the value is never in the cache request and is read afterwards for plain fields only, never for a password field or under one; a password field is never acted on by element | `uia.rs` (`reads_value`, `plan_act`) |
| Password fields in frames | The focused element (`GetFocusedElement`, any process) fails closed: when it is a password field without usable bounds, or UI Automation cannot say whether it is one, the frame is held (not sent). Other on-screen `IsPassword` elements of the window in front (Private mode: of the bound app's windows) are read via cached `FindAllBuildCache` (`IsPassword && !IsOffscreen`, 800 ms UIA timeout, resolving Store apps to their `CoreWindow`, up to 32, reused for 1 s) and painted black with a 4 px margin before the frame is encoded; an unreadable or timed-out window is blacked out whole for that frame | `uia.rs` (`focused_secure`, `collect_secure_rects`), `win/ax.rs`, `frame.rs` (`mask`) |
| Act, background | `InvokePattern`, `TogglePattern`, `SelectionItemPattern`, `ExpandCollapsePattern`, `ValuePattern.SetValue`, `SetFocus`; raw lines as messages posted to the target's own windows (`WindowFromPoint` checked against the target; keys go to the target thread's focus window, or, when Windows reports none because the app is in the background, its caret window, active window, then topmost window). The pointer never moves. Shortcuts with modifiers need drive mode. | `uia.rs` (`plan_act`), `background.rs`, `winlist.rs` (`first_window`) |
| Act, drive | `SendInput`, every record tagged `EVENT_TAG` in `dwExtraInfo`; typed text goes one character per call with a 15 ms pause (one burst lost and repeated characters in Windows 11 Notepad, public #939), shorter for lines over 801 characters so all pauses of a line stay within 12 s (6 ms at the 2,000-character cap); before each character after the first, a user key or button press, a scroll, lost hooks, a held modifier or another window in front stops the line and lets go of held keys; refused while the user holds left or right Shift, Ctrl, Alt or Win (keys the agent holds itself are left out); in Private mode every point and press must be on the target's window and keys go out only while it is in front; punctuation through `VkKeyScanExW` on the foreground layout | `keys.rs` (`drive`, `pace_typing`, `modifier_guard`, `require_on_target`) |
| Held keys and buttons | what the agent holds (`hold control`, `hold mouse`) is tracked and let go of on Esc twice, takeover, `release all`, a `SendInput` that Windows cuts short (including a character left half typed) and exit; `computer.input.nack` lists what was released | core `plan::Held`, `Input::release_all`; `keys.rs` |
| Esc twice, takeover | `WH_KEYBOARD_LL` and `WH_MOUSE_LL` on their own thread, never swallowing input; the session polls them between brain messages and before every command; if the hook loop fails (`GetMessageW` returns -1) the session stops as if Esc was pressed twice | `hooks.rs`, core `safety.rs`, `session.rs` (`poll_user`) |

Esc twice stops the session in every mode. In dry-run, moving the mouse alone
lets the preview continue. Clicking, scrolling or pressing a key can still
interrupt it. A `type` command only plans the text and sends no keystrokes.
In Drive, user input during a command or while the agent holds a key or button
cancels the rest of the batch and releases held keys (can be toggled in
Settings > Safety while Esc twice stays always on). Background and Guide let
you keep working.

Esc twice may not reach Freefall while a window running as administrator
has focus: Windows does not pass input meant for an elevated window to a
non-elevated process's hooks. Click a normal window first, or close the
terminal running `freefall-windows`. The client says so before the first frame.
When `--private APP` binds an app that runs as administrator (Task Manager,
for one), the client also says that Windows lets it see that app's windows
but not read its controls or act in it.

Drive mode needs a consent UI the headless binary does not have, so
`freefall-windows` refuses `--mode drive` today (TODO in
`clients/core/src/runner.rs`). The drive fixes above are tested with fakes on
any OS and, on the Windows runner, by `tests/e2e_windows.rs`; none has run on
a real desktop yet.

The session sends `platform: "windows"` in `session.create`, so the brain plans
ctrl shortcuts (`cmd` is the Windows key there), the safety gate confirms
Shift+Delete and checks other combos for risk, and typed text goes through
the Windows shell deny rules.

Coordinates: the client is per-monitor DPI aware (v2), so global points are
physical pixels and every display reports scale 1. Full-screen capture uses
the primary monitor (display 1). At startup, `--private APP` picks the monitor
showing the largest part of the app's topmost visible window. It stays on
that monitor for the session. If you move the app to another monitor, start
a new session there.

## Tests

```
make test-windows      # every decision above, on any OS
make check-windows     # the real backends type-check for x86_64-pc-windows-msvc, warnings denied
make test-clients      # plus the real brain: tests/brain_platform.rs checks ctrl is planned for this client
```

`tests/e2e_windows.rs` runs on a real Windows desktop only (the
`windows-latest` CI job sets `FREEFALL_WINDOWS_E2E=1`): it starts the brain
with a scripted fake model and the fixture app (`src/bin/fixture.rs`: a Name
field, a Password field holding a known secret, a button), binds to the
fixture in Private mode, types into the field and presses the button through
UI Automation, and checks that the fixture saw the press, the secret never
appeared in any tree, every read and frame was the fixture's, a full-screen
frame is a JPEG of the primary display, and the hooks turn the user's Esc
twice into a stop while ignoring the agent's own tagged Esc.

## What has never run on real Windows

Everything under `src/win/`, the fixture app and `tests/e2e_windows.rs` have
only been type-checked (`make check-windows`); there was no Windows machine
and the `windows-latest` CI job is waiting on GitHub Actions billing. The
first run there is the real test of: capture (monitor and per-window, the
first-frame wait, resize handling), the WIC JPEG settings, the UIA cache
request and pattern calls, posted background messages, SendInput, the hooks,
the fixture's element numbering, and the MSI. The OS-neutral modules listed
above are fully tested on macOS.

## Packaging

`packaging/build-msi.ps1` builds `Freefall-<version>-x64.msi` (WiX 5, pinned):
the release GUI app (`freefall-app.exe`) and CLI client (`freefall-windows.exe`)
in `bin\` (added to PATH), the python.org Windows embeddable Python in
`brain\python\` (version and SHA-256 pinned in the script),
`brain\manifest.json`, the brain and its dependencies next to it,
`freefall-brain.cmd` to start it on loopback, and `freefall.cmd`, the console
launcher. Only `bin\` goes on PATH, so `bin\freefall-brain.cmd` runs the brain
launcher one folder up: `freefall-brain.cmd` (arguments pass through, e.g.
`--port 8799`) and `freefall-windows` both work by name in a new terminal
(public #1105).

- **What a user sees.** The installer shows the license, its progress and a
  last page that says where Freefall was installed and that it is in the
  Start menu (WiX's UI extension, pinned to the WiX version). The Start menu
  entry "Freefall" (all users) opens the app, `freefall-app.exe`, with
  `freefall.ico`; it starts its own brain. "Freefall (command line)" runs
  `freefall.cmd`. It first says that the
  Windows preview plans each task and shows what it would do, and does not
  click or type yet. It starts the brain in its own minimized window through
  `freefall-brain.cmd`, unless a brain already answers. It waits up to a
  minute for the connection check to pass (`freefall-windows --fake` with no
  task: fake backends, so the check installs no input hooks and captures no
  screen), then asks for tasks and runs each one with `freefall-windows` in
  dry-run. `cmd.exe` runs both launchers, so no new program ships for them;
  the build writes them with CRLF line ends. Apps and features lists Freefall
  with links to the project and its issues, and removes it.
- **Install check.** The `msi` CI job and the release job run
  `packaging/check-msi.ps1` on the runner after the build. It installs the
  MSI silently and checks the Apps and features entry (name, version,
  publisher, uninstall command), the Start menu and Desktop entries and their
  targets, the installed files, CRLF line endings on every `.cmd` launcher,
  that the installed brain imports (including `pywin32` for MCP and
  `local-stt` / `onnxruntime`), and, with the PATH a new terminal gets, that
  `freefall-brain.cmd` and `freefall-windows.exe` resolve to the installed
  binaries and `freefall-brain.cmd --help` succeeds. It then runs
  `scripts/ci/check_installed_brain.py` so the installed client completes a
  loopback `--fake` handshake against the installed brain in a fresh temporary
  profile (no task or real capture, surfacing redacted output on failure). The
  script attempts uninstall in a `finally` block even if a check fails and
  verifies that the Apps entry, shortcuts, install folder and machine PATH
  entry are all gone.

- **Signed Python.** Windows Smart App Control, which runs only signed or
  reputable code, blocked the unsigned `_asyncio.pyd` and `_overlapped.pyd` of
  the earlier standalone CPython, so the brain could not start (public #810).
  python.org's embeddable Python is signed, and the build fails unless every
  `.exe`, `.dll` and `.pyd` in it has a valid signature from an exact,
  expected signer, matched by certificate thumbprint and common name: the
  Python Software Foundation for everything except `vcruntime140.dll` and
  `vcruntime140_1.dll`, which are Microsoft's: their own signature ("Microsoft
  Windows Software Compatibility Publisher"), or the Windows system catalog's
  ("Microsoft Windows"), which Windows can report instead because it ships the
  same DLLs. The SHA-256 pin on the archive fixes the files themselves. A
  failed check lists every file that did not match.
- **Hash-locked dependencies,** as the macOS DMG does: every dependency is an
  exact pin in `pyproject.toml` (with `pywin32`, mcp's Windows-only
  dependency, under a `sys_platform == 'win32'` marker), installed from
  `scripts/brain-lock-windows.txt` (`python3 scripts/dmg_brain.py lock`
  regenerates it with `uv pip compile --python-platform x86_64-pc-windows-msvc
  --generate-hashes`) with `--require-hashes --no-deps`, wheels only, from
  PyPI only, with `PIP_CONFIG_FILE` set to the null device and no `PIP_*`
  variable from the build machine. The build fails if the lock and the pins
  differ or if pip installed anything that is not an exact pin. The embeddable
  Python has no pip, so a host Python of the same minor version installs into
  its `Lib\site-packages` through a throwaway build venv, and the brain itself
  is built offline (`--no-build-isolation --no-index`) with the locked
  setuptools.
- **Only what the brain runs,** as the macOS DMG does (`PRUNE_SITE` in
  `scripts/dmg_brain.py`). setuptools is left out after the build: its
  unsigned launchers would ship, and its `distutils-precedence.pth` would run
  at every brain start. Of pywin32 only what mcp imports stays: `pywintypes`,
  `win32api`, `win32con` and `win32job` (with `_win32sysloader` and the
  pywintypes DLL). Pythonwin, COM, ISAPI, the service host, the demos, tests,
  headers and the other extension modules are left out. The build, and the
  install check on the installed copy, import these modules and fail if they
  do not load.
- **Still unsigned:** the client and the compiled parts of some dependency
  wheels (cffi, cryptography, msgpack, pillow, pydantic-core, pywin32,
  rpds-py, websockets). The build prints them; Smart App Control judges those
  by reputation.
- **Isolated brain:** `freefall-brain.cmd` runs `python.exe -I -B`, so user
  site-packages, `PYTHONPATH` and `PYTHONUSERBASE` cannot load code into it.
- **No build-machine paths:** the client is built with `--remap-path-prefix`
  for the checkout and the cargo home, pip installs with `--no-compile`,
  `direct_url.json` and the console-script launchers are removed, byte-code is
  compiled once with
  `python -B -m compileall -f -s <stage> -p brain\python --invalidation-mode unchecked-hash`,
  and the build fails if any staged file still names the checkout, the stage
  folder or the cargo home.

It builds a file; it does not sign, upload or publish. The `msi` CI job runs it
on every pull request, with Python 3.13 as the host.

```
pwsh clients/windows/packaging/build-msi.ps1 -HostPython python
```
