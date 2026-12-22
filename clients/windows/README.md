# Freefall for Windows

The Windows client: the shared Rust core (`../core`) plus real Windows
backends. The installed app has two binaries:

- `freefall-windows` — the headless CLI, unchanged. It talks to the brain over
  the loopback WebSocket like the macOS app does.
- `freefall-tray` — the native tray app. The Start menu shortcut launches it;
  it runs the long-lived session and the same CLI stays available in `bin\`.

```
freefall-windows [--brain ws://127.0.0.1:8765/v1/session] [--text "..."]
                 [--mode dry-run|background|guide] [--private APP] [--seconds N]
freefall-windows --fake ...      # fake backends, any OS: nothing captured or touched
```

## Tray app and first run

One tray instance runs per signed-in user (a per-user mutex in the session
namespace). Starting Freefall again from Start opens the running instance's
Ask window; it does not start a second brain. The tray menu has typed **Ask…**,
**Status…**, **Set up…** (the onboarding page again, with the saved choices;
Continue restarts the brain the app started with the new model, decider or
keys), **Retry**, **Stop** and **Quit Freefall**. It also lists the displays
(`Display 1 (1920×1080)`, the chosen one checked) and up to eight running apps
(`Private: notepad`): picking one saves it and restarts the session with the
new scope. The tray tooltip, the menu's Status line, the Status window and the
Ask and Status summaries show the scope and recipient: `Screen → OpenAI`,
`Private: Safari → OpenAI`, `Shared with OpenAI when you ask` while idle, and
`Stays on this PC` when nothing leaves the PC.

On first launch, before any brain starts, the onboarding page has four tabs
(Agent, What is sent, Permissions, Voice) and an optional Practice page. The
Agent tab runs each agent CLI's own status command (through `freefall setup
--json`: categories only), picks the provider, the safety checker and the MCP
tunnel, and saves keys. It also has the Share pickers (each display found,
**Whole screen** and the running apps as **Private: NAME**): the picked
display and Private app go with `check` and `continue`. The Input mode picker
offers **Dry run**, **Background**, **Drive** (off until **Allow Drive mode**
is turned on) and **Guide**; **Pointer speed** (Slow, Normal, Fast) and
**Ask before acting** with its countdown (1–10 s, default 3) are beside it.
The What is sent tab
is a gate: Continue needs the
disclosure accepted for everyone who receives data. The Permissions tab lists
what applies on Windows. Voice keeps spoken replies off by default. The page
offers **Try Demo** on every tab and **Finish** on Practice:

- **Try Demo**: a scripted model on this PC with a simulated screen. It needs
  no API key, makes no network connection and dry-runs one request without
  posting input to any app. The Demo brain always runs as its own loopback
  child; it never borrows a separately started brain.
- **Continue** / **Finish**: starts the session with the picked provider,
  decider, speech to text and input mode. Dry-run is the default; **Background**
  needs a Private app (it acts through that app's own windows and never moves
  the pointer); **Drive** needs **Allow Drive mode** (opt-in: it moves the real
  pointer and types with the real keyboard, and is refused without consent);
  **Guide** never acts.
- **Quit**: exits without starting a brain.

Freefall stops only the brain child it started itself. That child exits when
the tray app quits or goes away (its stdin closes and
`FREEFALL_EXIT_WITH_APP=1` is set). A brain someone started separately on
127.0.0.1:8765 is used as is, is shown as "already running (not managed by
Freefall)", and keeps running when Freefall quits. The tray never kills or
restarts a brain it did not start. The user's settings and `brain.log` live
under `%LOCALAPPDATA%\Freefall`.

Esc twice and the tray's **Stop** stop the current task; **Retry** resends the
last request; **Quit** removes the tray icon and stops our brain child. The
Stop, Esc twice, user takeover and a lost brain connection let go of every key
and button the agent holds and cancel the work in flight (see below). The CLI
and `--fake` keep their existing behaviour.

### Input modes, stop and confirmations

`freefall-windows` takes `--mode dry-run|background|drive|guide` (default
dry-run). `--mode drive` needs `--drive-consent`: it moves the real pointer
and types with the real keyboard, so it is refused without the explicit
opt-in. Dry-run plans every step and posts nothing; Guide refuses every acting
line itself (`bad_command: guide mode never acts`), whatever the brain sends.
Background acts on the bound target app only (Private mode): element lines go
through UI Automation patterns, raw lines are window messages posted to the
target's own windows, and the real pointer never moves and focus stays put.
Without a Private app, Background is refused (`no_target_app`).

Drive mode (`SendInput`, every record tagged `EVENT_TAG`) refuses while the
user holds Shift, Ctrl, Alt or Win (keys the agent holds itself are left out);
in Private mode every point, press and scroll must be on the target's window
(UIA element checks too) and keys go out only while the app is in front.
Whatever the agent holds is tracked and let go of by Esc twice, user takeover,
the tray's Stop, `release all`, a `SendInput` that Windows cuts short and
disconnect or exit; a held mouse button first goes back to where it went down.
Esc twice stops in every mode; takeover (user input interrupting commands or a
held key) is off in Background and Guide.

**Protected or unverified targets** are refused instead of escalating or
switching modes: the target's integrity level is read with
`OpenProcessToken` + `GetTokenInformation(TokenIntegrityLevel)`. A target at a
higher integrity level than Freefall (`protected_target: the target runs
elevated …`) or one whose level cannot be read (`protected_target: … could
not be verified`) is refused before any posted message, `SendInput` or UIA
action. Whole-screen Drive also checks the foreground window's process.

**Local screen text (OCR)** is off by default (`ocr=0`; turn on **Read screen
text on this PC (OCR)** in Set up… > Screen text and marks). When it is on,
`session.create` lists `ocr` in `capabilities` (only when Windows has an OCR
language for the user profile). Full-screen sessions send OCR-only element
tables (`source: "ocr"`, `role: "text"`, the line as `title`, its box in frame
pixels); in Private mode OCR is the fallback only when the accessibility table
is empty. The engine is `Windows.Media.Ocr` on this PC; no image or text goes to
a cloud OCR service. OCR rows are untrusted screen text, never app controls:
`press #N` clicks the centre of the box, `type #N` and `focus #N` are refused
(`bad_command`). Password fields are skipped: the bound app's fields in Private
mode, the fields of the app owning each line's centre on full screen (frames
only, never values). The brain prompt marks every row `[ocr]`.

**Numbered Set-of-Mark marks** are off by default (`set_of_mark=0`; turn on
**Numbered marks on the model's screenshot** in Set up… > Screen text and
marks, or pass `--set-of-mark`). With it on, the table is read before the
frame, each accessibility or OCR element's number is drawn on the copy of the
screenshot sent to the model (never on the user's screen), and the table sent
with it carries the same numbers.

**Browser and Electron pages (DOM)** are off by default (`web_dom=0`; turn on
**Read browser and Electron pages (DOM)** in Set up… > What is sent). In a
Private session bound to a Chromium browser or Electron app, the client looks
for a loopback Chrome DevTools endpoint already listening in that app's own
process (same pid and start time), reads `/json/version` and `/json/list`, and
follows only the page target whose title matches the bound window's active
tab. When the app has no endpoint, it turns Chromium accessibility on through
UI Automation. It reads that page's roles, names, ARIA text, shadow DOM and
semantic locators; never a background tab, another profile, a remote host or a
domain. Password and secure fields (`type=password`, or one-time-code/card
`autocomplete` tokens) and everything under them are never read. The page
viewport is mapped through the UI Automation document rectangle, so DOM rows
line up with screenshots and UIA rows (not `window.screenLeft`, which can be
the outer window). Element lines carry `[dom <locator>]` (or `[dom]`), and the
brain's element table numbers those rows like any other. Acting uses UI
Automation when the element is there; otherwise the page's DevTools connection
(mouse press at the viewport centre, focus, insert text), never the OS pointer.
Without a bound app, a whole-screen session still reads only the accessibility
tree.

**Pointer speed** (Settings: Slow, Normal, Fast; the macOS factors 0.65, 1 and
1.6) makes the agent's own pointer in Drive glide from where it is to each
target in steps (240 pt every 30 ms at Normal, so 156 pt or 384 pt at the same
pace). The planner's moves and the pointer lane's `move` lines use it; the
user's own mouse moves are never paced, and Background never moves the real
pointer at all.

**App and folder opening** (`open "name"`): a well-known home folder
(`downloads`, `desktop`, `documents`, …), an existing plain folder path (drive
path, UNC share or `~`, standardized first), or an app named `<name>.exe` in
the Windows folder, System32 or PATH (case-insensitive), opened with
`ShellExecuteW`. Dry-run resolves and reports (`open`: `app` or `folder`);
Background opens without bringing it forward, Drive brings it forward. In a
Private session only the target app can be opened; a folder or another app is
`off_target_app`. Missing names are `open_not_found`; a refused shell call
is `open_failed`. Files are never opened as folders.

**Instant commands and `client.state`**: every half second the page sends the
user's pointer (global points, through its display's scale), held keys, the
frontmost target (the target's name in Private mode, never another app's) and
in Drive the consent. Only changes go out (the pointer coarsened to 50 points
for the comparison), so the brain can place `scroll`, `click` and `type` at the
pointer. The tray's Ask/Status and the CLI send it too.

**Clipboard and selection**: `copy X Y W H` takes the PNG the brain cut from
the frame (base64, checked to be a PNG of at most 12 MiB) and puts it on the
clipboard as the registered `PNG` format (`OpenClipboard`,
`SetClipboardData`). The WinClipboard also reads the clipboard text
(`CF_UNICODETEXT`) and PNG (`GetClipboardData`): before the first `copy` or
Insert in a task the client saves what the user had, and restores it when the
task ends or stops (Esc twice, Stop, a finished or stopped task).
Dry-run reports it; Guide refuses it; a missing or bad
picture is `bad_command: copy came without a picture`, and a refused clipboard
is `copy_failed`. In Background, `press control+a` selects all the text in the
target's focused field through UI Automation `TextPattern`, verified to cover
the whole text (`ax-select-all`); the next `type` replaces the whole field
through `ValuePattern.SetValue` and verifies the result (`ax-value`, never an
append). A selection that changed is `stale_target`; a write that cannot be
verified is `replacement_unverified`. With no verifiable field the shortcut
stays refused in Background on Windows.

**Confirmations**: risky actions show a per-action prompt with **Now** and
**Cancel** in the Ask and Status windows (Enter is Now, Esc is Cancel) and a
countdown. The page shows the brain's summary and the whole seconds left
(`Confirm: … (3 s left; Now or Cancel, else it is not done)` in the summary
too). `confirm.request` carries `action_key` and the observed state; the reply
echoes `action_key`, and Now is invalidated when a newer frame or table changed
the observation (answered no). If the user does not choose Now before the
countdown ends, the client answers no and nothing is done; a second request
while one waits answers the first no; a resumed task invalidates an old
approval; Esc twice, Stop and a lost connection deny it. Turn **Ask before
acting** off to deny every confirmation without asking. The headless CLI
denies every confirmation (`ConfirmPolicy::Deny`).

**Action-level safety and audit (brain)**: every acting command carries its
observation (`WireCommand.observation`); the Windows client refuses a stale
frame or table with `stale_observation`. The brain enforces the per-app and
per-domain policy file (`safety_policy` or `<data_dir>/safety-policy.json`:
allow/deny/confirm capabilities and per-minute action rates), requires a fresh
confirmation for send/delete/pay/credential actions proposed from untrusted
DOM, OCR or screen-instruction provenance, reconciles uncertain in-flight
actions instead of replaying them, and keeps the redacted
`<data_dir>/action-audit.jsonl` trail inspectable and clearable with
`freefall audit [show|clear]`.

### Drawing, the companion and Guide

The session advertises the `draw` capability, so the brain sends the `x-draw`
lines: `box`, `highlight`, `circle`, `ellipse`, `line`, `arrow`, `stroke`,
`step`, `label`, `card`, `text`, `pen`, `marker`, `erase` and `answer` (with
the aliases `rect`, `rectangle`, `oval`, `polyline`, `highlighter`, `badge`,
`eraser` and `callout`, and an `ink` prefix), plus `point X Y ["label"]`,
`point #N ["label"]` and `clear`. They are acknowledged with
`observed.via: "overlay"` and **never post input**, in every mode — Guide
included, where a whole scenario of pointers, shapes, ink and an answer card
produces annotations with zero posted events. The parser, limits (120-char
labels, 600-char cards, 4000-char answers, 48 stroke points, 64 ink moves,
steps 1-99, widths 1-24, speeds 50-4000, `#RRGGBB[AA]` alpha floor `40`,
refused system marks), secret-asking text check, link stripping, placements,
the board (24 drawings on screen, the oldest unkept pushed out; 8 kept;
about 6 s then a fade), card and answer layout, secure-field check, hit
testing and per-display clipping live in `clients/core/src/draw.rs`, tested
on any OS.

Drawings of `#N` use the named element table (`WireCommand.element`, mapped
from the frame's pixels to global points); a missing or dropped table or an
element that changed is `stale_target`. Out-of-frame points, two equal arrow
points and other bad geometry are `bad_command`; over the limits is
`draw_limit`; with drawing turned off in Settings every new drawing is
`draw_paused` (erase and clear still work). `draw_secure_field: never drawn
over a password field` refuses any drawing whose ink would cover a password
field: in Private mode the bound app's fields (`WinAx::secure_fields`, UI
Automation cached `IsPassword` frames only — never a value, never below a
password field — mapped to global points through each display's scale); in
full screen the fields of the app owning the window under the drawing
(`WinDesktop::target_at`, `WindowFromPoint` + its process instance).

**The overlay** (`win/overlay.rs`): one topmost, layered, non-activating
`WS_POPUP` panel per display, placed at the monitor's physical rectangle
(`origin × scale`, `size × scale`) so mixed-DPI monitors line up, clipped to
each panel. Shapes, ink, labels, note cards and the answer card are drawn
into a premultiplied BGRA DIB (`CreateDIBSection` + `UpdateLayeredWindow`);
GDI text (`DrawTextW` on a scratch DIB) gives coverage masks composited in
the drawing colour. Highlight, box, circle, ellipse, curved and straight
arrows, smoothed stroke/pen/marker ink drawn at its pace, numbered step
badges, label pills with the Freefall mark, text, note cards and the answer
card (Markdown headings, bullets, numbered lines, code and rules). The
panels are click-through (`WS_EX_TRANSPARENT`) everywhere except over a
drawing's outline, label, badge, card or close button; a click is hit-tested
by the same pure layout as the drawing (`GetAsyncKeyState` reads the buttons
without a message loop). The close button (on the hovered drawing) and a
card tap dismiss a drawing and send `draw.event dismissed` (right-click
too); `erase @id` and `erase X Y W H` remove drawings on the overlay.

**The companion** is a pill at the top centre of the display holding the
pointer: a status dot whose animation and colour follow the task (Working
canopy pulse, Paused/Waiting/Confirm amber, Listening teal, Error red, Done
green) and the current label, or the confirmation summary and seconds left.
It is always click-through (never blocks the app under it). **Guide's
pointer** (`point X Y "label"` or `point #N`) draws a pulsing orange ring,
ripple and label for 4 s; `point "..."` (the brain's pointer lane) stays a
noop.

**Capture visibility**: the panels are excluded from screen capture with
`SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` unless the model may see
the drawings — full screen with drawings visible (`draw.visible` in
`session.create`, which is never sent in Private mode). Settings has
**Let Freefall draw on my screen** (`drawings=1`, the default) and **Let the
model see its drawings** (`drawings_visible=1`, the default; disabled while
drawing is off). `visible_to_model` and the capability follow those settings
and the capture scope.

**The answer card** has **Copy**, **Insert** and close: Copy writes the
answer's exact text on the clipboard (`CF_UNICODETEXT`); Insert sends
`answer.insert` with the text flattened to one line by the same rule as the
brain (whitespace collapsed, Unicode control and format characters removed,
at most 2000 chars). The brain runs it as a `type` line through the safety
gate in the session's mode, and the next `type` line is its own: in Private
Drive, when the shared app is not frontmost, it is refused before any backend
with `off_target_app: Private mode inserts only into <app>; switch to it and
try again`; otherwise the normal mode, target and safety checks apply (Dry
run plans it, Guide refuses it). A brain `insert` or `bad_event` error, Stop,
Esc twice/takeover and a finished task clear the wait. One Esc clears every
drawing and sends `draw.event cleared` (with the `@id`s); Esc twice still
stops everything. The background model can `clear` its own drawings.

### Voice: push to talk and spoken replies

Hold **Ctrl+Space** (or the shortcut picked under **Push to talk (hold)** in
the Voice step; the quick picks offer Ctrl+Shift+Space, Alt+Space,
Ctrl+Alt+Space, F8 and F9, and **Change** records any one key with
modifiers) in any app to talk. Releasing samples the pointer at that moment (whole global points)
and sends it with `input.audio.end`, so a spoken instant command ("click",
"scroll down") lands where the user pointed; typed Ask sends no pointer.
While the keys are held the microphone's chunks go to the brain as media
kind 2 (PCM16 24 kHz mono, 40 ms buffers through WinMM waveIn); a tap with
no audio still ends with its pointer, and the brain's `audio_empty` reads
as "No speech heard". The talk key's own chord is filtered out of the
user-input monitor (`hooks::TalkFilter`), so holding it to talk never takes
over the agent or NACKs a command. One session accepts typed and spoken
requests; one that arrives while a task runs gets "A task is running. Press
Stop first." and never drops the running task. Holding the talk keys in an
idle stopped session connects again.

The **Microphone** picker picks an input device by name or **System default**;
a device that is unplugged falls back to the system default. The Windows
microphone privacy setting (Settings > Privacy & security > Microphone, the
per-user `ConsentStore\microphone\NonPackaged` value) is checked before
opening: blocked access, no microphone at all and a device that cannot open
each read as their own plain line (`AudioStartError::line` in core
`voice.rs`), shown in Ask and beside the companion, while typed Ask keeps
working. **Open microphone settings** opens the Windows Settings page.

**Speech to text** offers **Cloud** (the brain's default: your voice goes
with your request to the companies you agreed to), **Whisper on this PC**
(`whisper-local`: a loopback Whisper server on `127.0.0.1:8178`, your voice
stays on this PC), and the same on-device models as the macOS app
(`parakeet:v3`, recommended, 670 MB; `canary:180m-flash`, 580 MB;
`whisper:small`, 250 MB; `whisper:turbo`, 1.1 GB). The MSI ships the
`local-stt` extra (onnxruntime, onnx-asr, numpy) in its brain. The setup
page reads what is on disk (`freefall speech-model status`), downloads one
model at a time with progress and Cancel (`speech-model install <model>`,
every file hash checked by the brain), and removes one (`speech-model
remove <model>`). `SpeechModels` in `clients/core/src/voice.rs` is the pure
state machine; the background child lives in `win/speechmodel.rs`, so
status, download and removal work during first-run setup before any brain
server exists.

**Also speak replies** is off by default (`voice=0`); answers are always
written in Ask. When it is on, each `say` line is read out loud by the
on-device SAPI voice (**On this PC**, the default: nothing leaves the PC and
it needs no key) or by **OpenAI** (`voice_engine=openai`: `gpt-4o-mini-tts`
streamed over WinHTTP as PCM and played through WinMM waveOut; it needs a
saved OpenAI key and falls back to the on-device voice without one, or when
the cloud fails before playing). The voice picker lists the installed SAPI
voices (from the registry, per-user tokens too) or the cloud voices (`alloy`
… `shimmer`, default `alloy`). **Play a test reply** reads one sample line
in the picked voice (`TEST_REPLY_TEXT`, `win/speech.rs::play_once`), even
before Continue and without a session. The talk key, Esc, Stop and exit
silence playback at once. The brain's audio errors read distinctly
(`voice::classify_brain_error`: silence, busy transcription, busy task,
missing key, past 120 s, missing on-device model, transcription failed),
shown as `Voice: ...` in the Ask and Status summaries, the tray menu and
tooltip and the companion, never as a task error.

`settings.ini` gains `talk_key` (`ctrl+space`, the default; any safe shortcut
or one of the presets `ctrl+shift+space`, `alt+space`, `ctrl+alt+space`, `f8`,
`f9`), `open_key` (the shortcut that opens the Ask window from any app:
`win+shift+space` by default, empty = none), `stop_key` (an extra stop
shortcut; empty = none; Esc twice always stops too), `memory` (`1` by
default: remember recent tasks and stated preferences), `microphone`
(device name; empty = the system default), `voice_engine` (`system`, the
default, or `openai`) and `voice_name` (a SAPI voice id or a cloud voice;
empty = the default). The setup catalog sends `talk_key`, `talk_keys`,
`open_key`, `stop_key`, `memory`, `microphone`, `microphones`,
`voice_engine`, `voice_name`, `voices`, `cloud_voices` and `speech` (the
models with their state and progress); the page posts `speech` (action
`status`, `install` or `remove`, with `model`), `speechCancel`,
`openMicSettings` and `testVoice` (`voice_engine`, `voice_name`).
`session.create` lists `voice.out` in `capabilities` when the
client can speak, and `input.audio.end` carries the release `pointer`
(protocol v1).

### Task history, steps and memory

Every `task.updated` gets one record (a fresh id, start time and mode, even
when the brain restarted and numbers tasks from 1 again); `origin` says
whether the user started the task, and `notes` (a string or a list) is kept
on the record. Each finished command becomes a step with its six clocks from
`clock.report` (See, Send, Think, Act, App, Check, in ms; null when not
measured): `clients/windows/src/history.rs` holds `TaskBook`, `Step` and
plain words (`Typed "Jev"`, `Clicked`). History is saved in
`%LOCALAPPDATA%\Freefall\history.json` (cap 200 tasks, atomic writes).
The Ask and Status pages show the active task's steps (**Now**, with Stop)
and the latest finished tasks (**Recent**, at most three). **History…** in
the tray menu and the History button open the History window: tasks by day
(Today, Yesterday, Earlier), search, a keyboard listbox (↑ ↓, Home, End,
`aria-activedescendant`), each action's six clock bars and accessibility
label, **Replay in Dry-run** (sends `input.text.append` with `replay: true`
in a Dry-run session, so memory never stores it again) and **Copy log**
(`CF_UNICODETEXT` through `win/clipboard.rs::copy_text`).

Memory is opt-in in Set up… (on by default), inspectable and clearable
there: when on, only tasks the user started (`origin: "user"`, active, never
Demo's scripted run) are remembered, newest first, with stated preferences
("Remember that …", "I prefer …", "always …") — at most 12 tasks, 12
preferences and 200 characters per entry. Anything that looks like a key or
password is dropped, and a task that mentions password, passcode, API key,
secret or token is not stored at all. The file is `~/.freefall/memory.json`
(`%USERPROFILE%\.freefall\memory.json`), the same place the macOS app keeps
it, written atomically. Only a short summary (`memory.set`, at most 1500
characters, `MAX_MEMORY_CHARS` 2000) goes with a request to the planner;
clearing or turning memory off sends `memory.set` with empty text, which also
drops the brain's earlier tasks of the session. The body of the request is
unchanged: memory never reaches the run log.

### Per-app notes

Per-app notes are the brain's (`src/freefall/app_notes.py`,
`freefall notes`). Set up… > **Notes for one app** lists, adds and removes
them by running the bundled brain's Python directly
(`-B -m freefall.cli notes --json …`, `win/notesmodel.rs`; one command at a
time, no brain server needed). The picker offers the running apps by their
executable names (Freefall itself left out, each name once, sorted); the
brain matches names by `app_key` (case, surrounding spaces and a trailing
`.exe` do not matter). Notes are capped at 10 apps, 5 notes each and 200
characters, stored in the brain's data folder (`~/.freefall/app-notes.json`
by default), with its Windows file lock (`msvcrt.locking`) and atomic
replaces. An app's notes are sent with a request only while that app is the
session's target app or the app the client reports as frontmost: on the
whole screen `client.state.frontmost_app` is the frontmost app's own
executable name (`Desktop::app_name`); in Private mode it is the target's
name when the target is frontmost and null otherwise (another app's name is
never sent). They never turn confirmations off.

### Shortcuts

`Shortcut` in `clients/windows/src/tray.rs` is one key plus Ctrl, Alt, Shift
or Win: any letter, digit, F1–F24, Space, Tab, Enter, arrows, Home/End,
Page Up/Down, Insert, Delete, Esc or common punctuation. `shortcut_conflict`
refuses Esc (kept for stopping), duplicates among Freefall's shortcuts, a
plain key without Ctrl, Alt or Win (other than F1–F24), and Windows' own
shortcuts (Ctrl+C, Ctrl+V, Alt+Tab, Win+Tab and others); Win+Space is a
non-blocking warning (keyboard input switching). The Voice page's recorders
(**Push to talk (hold)**, **Open the command box**, **Also stop with**)
record a chord with Esc to cancel and show the conflict in place; the host
validates the choices again before saving and reports an unsafe saved
shortcut by falling back on load. The talk chord stays held-only through
`GetAsyncKeyState` (polled in `win/audio.rs::talk_held`) and is filtered out
of the user-input monitor (`hooks::TalkFilter`) so it never takes over or
NACKs a command. Open and stop are registered as Windows hotkeys
(`RegisterHotKey` with `MOD_NOREPEAT`, handled as `WM_HOTKEY` on the tray
window); a hotkey another app already holds is named in the page instead of
failing silently. **Stop everything** stays **Esc Esc** and cannot be changed.

### Built-in updates

The tray menu's **Check for Updates…** asks GitHub once for a newer signed
release; the opt-in **Check for updates once a day** switch in Set up… >
What is sent (off by default) does the same at most once a day after the
app has been open 30 seconds, and only tells: the Ask page shows "Freefall
X is available (you have Y)." with **Download…** and **Later**. The network,
the signed manifest (`freefall-update.json` with its Ed25519 signature) and
the MSI's SHA-256 live in the brain (`freefall/update.py`): the app runs the
bundled brain's Python as `python -I -B -m freefall.cli update check --json
--current VERSION --platform windows-x64` or `update download --json
--progress --current VERSION --platform windows-x64 --to DIR` (into
`%LOCALAPPDATA%\Freefall\Updates`). The
installed version is Windows Installer's DisplayVersion for the Freefall
product (`win/update.rs::installed_product`, the registry's LocalPackage
and DisplayVersion); a build without an installed product uses its own
version. This build ships no update key (`src/freefall/update_keys.json`
is empty), so in production a check answers `no_key` and the **Freefall
update** prompt only points at the releases page; tests and the proof use
a throwaway Ed25519 key through `FREEFALL_UPDATE_TEST_FEED` and
`FREEFALL_UPDATE_TEST_KEYS` against a fake GitHub on loopback.

The prompts are explicit: **Freefall update** is a WebView2 dialog (the
`update` page of the React UI) with the title, the detail and the buttons
the host sends – **Freefall X is available (you have Y). Download?** with
**Download**, **Later** and **Release notes**; after Download verifies the
MSI (the signed manifest, its SHA-256 and its Authenticode signature),
**Ready. Restart and install?** with **Restart** and **Later**; **Go back
to Freefall X?** with **Go back to X** and **Keep X**; and messages with
**OK** and **View releases**. Nothing downloads without the click on
Download, and Restart waits while a task runs (**Stop the current task
first. Freefall restarts to install the update.**).

The MSI's Authenticode signature is checked with PowerShell's
`Get-AuthenticodeSignature` (WinVerifyTrust): a build signed by a publisher
accepts only an installer signed by the same publisher and named by the
signed manifest; an unsigned build relies on the signed manifest plus the
SHA-256 and says so on the restart prompt (`UNSIGNED_NOTE`), and a broken
or tampered signature is refused. Both the checker and the install helper
start Windows PowerShell 5.1 with `PSModulePath` removed from the child's
environment: started from a PowerShell 7 window, the tray app inherits a
`PSModulePath` that names PowerShell 7's own modules first, and 5.1 then
cannot load PowerShell 7's `Microsoft.PowerShell.Security` (so
`Get-AuthenticodeSignature` is not found and a valid or unsigned file
reads as a broken signature). Without the variable, 5.1 builds its own
default module path. On **Restart** the app keeps the installed
product's cached MSI as `%LOCALAPPDATA%\Freefall\Freefall-previous.msi`,
writes `update-state.json` (from, to, launches, brain failures), stops its
brain, quits, and a PowerShell helper (`Freefall-install.ps1`) waits for it
to exit, runs `msiexec /i <msi> /qn /norestart` (through UAC when the app is
not an administrator), removes the downloaded MSI and starts the installed
app again. The new build counts its launch and its brain's first good start
confirms the update; two failed brain starts in a row add **Go back to
Freefall X…** to the menu and ask **Go back to Freefall X?**: the helper
uninstalls the newer product (`msiexec /x` its product code, the Uninstall
key's name) and installs the kept previous MSI, then clears the state and
the kept MSI.
`packaging/check-msi-update.ps1` proves this on real Windows from the
0.2.0 and 0.3.0 MSIs.

### Live: voice and screen

Live keeps one realtime multimodal model connected: while it is on the
microphone streams continuously to it as PCM16 24 kHz (media kind 2, never
`input.audio.end`) and changed screen frames go up about four times a second
(media kind 1). `live.start` names the supported provider
(`gemini-live:gemini-4-live`, `gemini:...`, `openai-realtime:gpt-realtime-2.1`,
`realtime:...`, `openai:...`; demo uses the scripted `fake:fixture`) and
whether the live model's voice is played (it follows **Also speak replies**).
`live.state` reports whether it is on, its provider and fps, or why it failed;
`live.transcript` and `live.activity` update the preview, and a barge-in drops
queued voice (media kind 3, played by `WinAudioOutput` through WinMM waveOut).

The Ask and Status windows show a **Live** switch row with the **Mic on** pill
(the microphone open) and **Sharing: ...** (naming the Live model's company
while Live is on); the tray menu has **Live** too, and the status line,
summary and tooltip include it. Turning Live on while **Voice stays on this
PC** is refused (`whisper-local` or an on-device speech model,
`voice::voice_stays_local`) and the switch is disabled in the page; the Live
model's company must be accepted in the disclosure first (Set up… > What is
sent names it on a later run). Turning Live off sends `live.stop`, closes the
microphone and drops queued voice. A microphone that cannot open or fails part
way closes Live with its reason (`Microphone unavailable...`) and typed Ask
keeps working; a lost brain connection turns Live off and closes the
microphone. Turning Live on again starts a fresh live session, and a settings
or scope reconnect keeps Live on when it was on. `session.create` lists `live`
in `capabilities` when the client can capture audio and play voice
(`CAPABILITIES[4]`).

`freefall bench live` runs on Windows too, through the Windows fixture
(`freefall-fixture.exe`: a Name field and a **Press me** button) and the
headless `freefall-windows.exe --stay`. Each run opens a fresh fixture, the
headless client in Background mode bound to it (`--private freefall-fixture`),
the in-process brain and a scripted WAV request; success is the fixture's own
`pressed name=Jev` line, never the brain's transcript. The report
(`results.json`, summary and table) has the same success rate, median/p95
latencies, first-action frame split and cost columns as macOS. For the
offline scripted bench use `--planner fake:fixture --live-provider
fake:windows-fixture`; Windows has no overlay companion, so `--clients
headless` lists just that one client (the `overlay` name runs the same
headless client). `--freefall` and `--fixture` override the binaries, which
are found under `clients/target/release`, `clients/target/debug` or PATH.
Build them with `cargo build -p freefall-windows --bin freefall-windows --bin
freefall-fixture`.

### Models, keys and sharing

`settings.ini` holds `onboarded=1`, `demo=1`, the picked `provider`, `model`,
`decider`, `stt`, `voice` (spoken replies, off by default), `talk_key`,
`open_key` (empty = none), `stop_key` (empty = none), `memory=1` (the
default; `0` sends no memory), `microphone`, `voice_engine`, `voice_name`,
`live_provider` (a supported
realtime provider; `gemini-live:gemini-4-live` by default), `accepted` (who
the user agreed to), the MCP `tunnel` address, the shared `display` (1 = the
primary monitor, written only when it is not 1), the `private` app name,
the comma-separated `exclude` list of apps hidden from capture, the input
`mode` (`dry-run`, `background`, `drive` or `guide`), `drive=1` for the
Drive opt-in, `confirm=1` (the default; `0` denies without asking),
`countdown` (1-10 s), `pointer_speed` (`slow`, `normal` or `fast`),
`drawings=1` (let Freefall draw on screen; the default),
`drawings_visible=1` (let the model see its drawings; the default),
`web_dom=0` (read the bound browser or Electron page's DOM; off by default),
`ocr=0` (local screen OCR with Windows.Media.Ocr; off by default) and
`set_of_mark=0` (numbered marks on the model's screenshot copy; off by
default). The command line flags are `--ocr` and `--set-of-mark`.
Unknown values are ignored. The tunnel token is never written there.

API keys are never in `settings.ini`: each is one generic credential in the
Windows Credential Manager, target `Freefall|<KEY>`, e.g. `Freefall|OPENAI_API_KEY`
(`credentials.rs`). The app hands saved keys only to the brain child it starts,
in that child's environment, with their names in `FREEFALL_APP_KEYS`. A brain
someone else started gets none of them, and the status summary says so.

The brain is started with `--provider` (the picked provider and model),
`--decider` (the picked safety checker: `local`, `openai:gpt-6-luna`,
`structured:<provider spec>` or `jev:...`) and `--stt` when one was picked;
Demo keeps `fake:demo`, `fake` and `fake:` and gets no key.

The first run sends the page the first-run text plus the setup catalog
(`firstRun` and `onboarding`: providers, decider choices, saved key names, the
disclosure, the settings so far, the displays (`displays`), the running
apps (`apps`) and the voice catalog (`talk_key`, `talk_keys`, `open_key`,
`stop_key`, `memory`, `microphone`, `microphones`, `voice_engine`,
`voice_name`, `voices`, `cloud_voices`, `speech`, `live_provider` and
`live_providers`)). It also posts `memory` (the entries, for inspection and
Clear) and `openNote`/`shortcutNote` when a hotkey is held by another app.
The page posts `check` with its choices (and `open_key`, `stop_key`,
`memory`); the page also posts `live` (`on`) from the Ask and Status Live
switch, `notes` (action `list`, `add`, `remove` or `clear`, with `app` and
`note`) for per-app notes, `memory` (action `clear` or `refresh`), and from
the Ask/History pages `stop`, `history`, `replay` and `copyLog`. The app
runs the brain's `freefall setup --json` in the background (agent
categories, a trusted cloudflared, permissions and the tunnel check, no key in
its arguments; `--memory-on` while memory is on, so the disclosure says what
it sends) and posts `checks` (or `checksError`) for that selection. The
page can post `saveKey` and `forgetKey`; the app answers `keySaved`, never a
key value. `continue` may carry `settings` and the accepted recipients; the
app checks them again (a recipient not accepted asks for the disclosure
again), saves the tunnel token in the Credential Manager and starts the brain.
`freefall setup --json` (brain side, `src/freefall/setup.py`) reports the same
catalog with who receives data, the disclosure text, agent CLI categories and
the tunnel check, using names only.

## Look

The tray dialogs (first run, Ask and Status) are WebView2 windows hosting a
React 19 page from `clients/windows/ui`, built with Vite and Tailwind CSS v4
into `bin\ui\` and served from the `freefall://` custom protocol (WebView2
loads it as `http://freefall.localhost`). The typeface is Inter (SIL OFL),
bundled in `bin\fonts\`. The look is the Liquid Glass kit at
github.com/bilalgursen/liquid-glass, its WebGL2 engine copied verbatim: a
scene of a deep wall, four colour discs and a scrim; clear glass pills and
buttons that bend it; frosted panes for the first-run text and the summary;
and a status pill in the window header. The Windows app theme picks dark or
light (`FREEFALL_UI_THEME=dark|light` overrides it for one run). Motion
(`motion`, pinned 15.0.3, imported from `motion/react`; MIT, bundled into
`bin\ui\`) moves the page like the kit's own glass: the selected onboarding tab
is one lens that slides between the tabs on a spring (the kit's
`SPRINGS.slide`), a new page's title, line and panel arrive out of the kit's
swap blur (`glass-in`, 0.38 s), the voice switch's knob springs like the
kit's press and the status pill's dot eases to its new phase's colour.
`prefers-reduced-motion` makes each change instant.

The page and the tray app talk in JSON. The page posts `ready`, `ask`,
`demo`, `confirm`, `continue`, `saveKey`, `forgetKey`, `quit`, `close` and
`drag`; the tray app posts the status (including the input mode and a waiting
confirmation), the first-run text with the setup catalog (`onboarding`) and
the answer to a key (`keySaved`). Esc and Enter are handled in the page (Esc
quits the first run and closes Ask or Status; Enter continues the first run
and sends the Ask request; while a confirmation waits, Enter is Now and Esc is
Cancel), and dragging the header moves the window. The
windows are per-monitor DPI aware and rounded.

WebView2 is the Evergreen runtime: present on Windows 11, and installed on
Windows 10 by Microsoft Edge updates. The page makes no network requests;
the tray app passes `--disable-background-networking` and the other WebView2
switches that keep background traffic off (`FREEFALL_UI_BROWSER_ARGS` appends
extra switches for one run, as the MSI proof's debugging port does).

Dry-run is the default. Full screen is the default capture scope; `--private
APP` (the executable name, e.g. `notepad`) binds the session to the topmost
running instance of that app (pid plus process creation time). Background
mode needs `--private APP`: it only acts on the bound app, and a full-screen
session binds none. The client prints what it shares before the first
frame, and Windows draws its yellow capture border around it while the run
lasts. `--private WindowsTerminal` is refused: its tabs can hold other
programs, so the agent could see or type into the wrong one. Start a shell in
a console window of its own (`conhost.exe powershell`) and name the shell.
A Store app is found by its own executable (`Notepad`, `CalculatorApp`), not by
ApplicationFrameHost, which draws every Store app's frame:
`--private ApplicationFrameHost` is refused for that reason. When no window
matches, the error lists the visible windows it considered (title, executable
file name, and why each did not count); titles can name your files, so edit
them before sharing that list.
Esc twice stops everything.

Command results and replies go to stdout. The exit status is 0 when the task
is done, when you stopped it with Esc twice, or when there was no `--text`
(a connection check); 1 when the brain stopped the task, `--seconds` ran out
first or the run failed (no brain, for one), with the reason on stderr; 2 for bad arguments, including a blank
`--text`. The Linux client (`freefall-linux`) shares this runner.

If every build script fails on Windows with `LNK1104: cannot open file
...build_script_build-*.exe`, the checkout path is too long: files under
`clients\target` add about 130 characters, and the linker cannot open paths
over 260. Clone to a shorter path, or point Cargo at a short folder for the
session:

```powershell
$env:CARGO_TARGET_DIR = "C:\ft"
```

## What each part does

| Part | Windows API | Decisions (tested on any OS) |
|---|---|---|
| Process identity, window list | `OpenProcess` + `GetProcessTimes` (exited processes refused), `EnumWindows`, `IsWindowVisible`, `IsIconic`, `DWMWA_CLOAKED`, `DWMWA_EXTENDED_FRAME_BOUNDS` | `winlist.rs` |
| Displays and coordinates | `EnumDisplayMonitors`, `GetDpiForMonitor` (`MDT_EFFECTIVE_DPI`): monitors in global points with their own scale; re-read for every frame (a change closes the streams) | core `privacy.rs`, `gate.rs`; `win/capture.rs` |
| Capture, full screen | Windows.Graphics.Capture monitor item of the picked display, D3D11 staging readback, WIC JPEG; excluded apps' windows blacked out; empty frames (a minimized or mid-resize window) are skipped | `frame.rs` (crop, blacken, fit the longer edge to 1920), core `gate.rs` (changed rect, 1 s heartbeat) |
| Capture, Private mode | one capture item per top-level window of the target, composited on black; no window or a failed window capture means no frame; `Frame.owner` is the target; the owner and start time are re-read before and after each read and sharing stops when the app exits, is replaced or is excluded | `frame.rs` (composite), `winlist.rs` (paint order, excluded bindings), core `privacy.rs`, `session.rs` |
| Accessibility | `IUIAutomation`, `ElementFromHandleBuildCache` on the target's windows, one cache request (control view, subtree) | `uia.rs` (`to_ax`, rect mapping, re-locating an element) |
| Local OCR (opt-in) | `Windows.Media.Ocr` (`OcrEngine.TryCreateFromUserProfileLanguages`, `RecognizeAsync`) on the frame decoded with `Windows.Graphics.Imaging` (`BitmapDecoder`, `SoftwareBitmap`); words' `BoundingRect` unioned per line and mapped to frame pixels; no cloud service | core `privacy.rs` (`ocr_elements`: untrusted `source: "ocr"` rows, reading order, cap, secure-field skip), `session.rs` (`read_table`, `secure_rects`, `run_ocr_element`); `win/ocr.rs` |
| Set-of-Mark markers (opt-in) | Table read before the frame; pure core `markers.rs` draws numbered badges into the decoded BGRA copy; WIC/Windows imaging encodes the marked JPEG only for the brain, never the screen | core `markers.rs`, `session.rs` (`read_table` before send, `send_table_rows`); `win/ocr.rs` (`WinMarkers`) |
| Browser/Electron DOM (opt-in) | Loopback DevTools HTTP (`/json/version`, `/json/list`) and WebSocket (`Runtime.evaluate`, `DOMSnapshot.captureSnapshot`, `Accessibility.getFullAXTree`, `Input.dispatchMouseEvent`, `DOM.focus`, `Input.insertText`); or `ElementFromHandleBuildCache` on the Chromium render widget to turn accessibility on; `GetExtendedTcpTable` to find the bound process's loopback listener | `win/dom.rs`, `win/ax.rs` (`uia_viewport`, `ask_chromium`, `act_dom`); core `dom.rs` (string table attributes, explicit viewport, password and shadow DOM) |
| Secure fields | `IsPassword` cached; the value is never in the cache request and is read afterwards for plain fields only, never for a password field or under one; a password field is never acted on by element; the same cached frames (never values or subtrees) are reported to the drawing layer so nothing is drawn over one | `uia.rs` (`reads_value`, `plan_act`), `win/ax.rs` (`secure_fields`); core `draw.rs` (`secure_covers`) |
| Act, background | `InvokePattern`, `TogglePattern`, `SelectionItemPattern`, `ExpandCollapsePattern`, `ValuePattern.SetValue`, `SetFocus`; raw lines as messages posted to the target's own windows (`WindowFromPoint` checked against the target; keys go to the target thread's focus window, or, when Windows reports none because the app is in the background, its caret window, active window, then topmost window). The pointer never moves. Shortcuts with modifiers need drive mode. | `uia.rs` (`plan_act`), `background.rs`, `winlist.rs` (`first_window`) |
| Act, drive | `SendInput`, every record tagged `EVENT_TAG` in `dwExtraInfo`; typed text goes one character per call with a 15 ms pause at every length (one burst lost and repeated characters in Windows 11 Notepad, and squeezing long lines down to 6 ms still corrupted 2,000-character runs, public #939); the brain refuses a Drive `type` line over 1,000 characters (about 15 s) and tells the model to split it; before each character after the first, a user key or button press, a scroll, lost hooks, a held modifier or another window in front stops the line and lets go of held keys; refused while the user holds left or right Shift, Ctrl, Alt or Win (keys the agent holds itself are left out); in Private mode every point and press must be on the target's window and keys go out only while it is in front; punctuation through `VkKeyScanExW` on the foreground layout; the agent's pointer glides at the pointer speed, the user's mouse is never paced | `keys.rs` (`drive`, `pace_typing`, `modifier_guard`, `require_on_target`), `pointer.rs` (`lane`) |
| Act, protected targets | `OpenProcessToken` + `GetTokenInformation(TokenIntegrityLevel)`: a higher-integrity target (or one whose level cannot be read) is refused with `protected_target` before any posted message, `SendInput` or UIA action; whole-screen Drive checks the foreground window's process | `integrity.rs`, `win/probe.rs` (`integrity`, `protected`) |
| Selection (background) | `GetFocusedElement` + `IUIAutomationTextPattern.GetDocumentRange().Select()` and `GetSelection` (the whole text is selected, never a password field); the next `type` sets `ValuePattern.SetValue` and reads the value back | `ax.select_all`, `replace_selection`; core `session.rs` |
| Open, clipboard | `ShellExecuteW`, known folders and PATH `<name>.exe` lookup (`resolve_open`); `OpenClipboard`, `SetClipboardData` with the `PNG` format and `CF_UNICODETEXT` (the answer card's Copy) | `open.rs`, `win/desktop.rs`, `win/clipboard.rs`; core `clipboard.rs`, `draw.rs` (`for_insert`) |
| Drawings, companion, Guide | `CreateWindowExW` (per display `WS_POPUP`, `WS_EX_LAYERED \| WS_EX_TRANSPARENT \| WS_EX_TOOLWINDOW \| WS_EX_TOPMOST \| WS_EX_NOACTIVATE`), `CreateDIBSection`, `UpdateLayeredWindow`, `CreateFontW` + `DrawTextW` text masks, `SetWindowDisplayAffinity` (`WDA_EXCLUDEFROMCAPTURE` unless full screen with drawings visible), `GetAsyncKeyState` clicks, `GetCursorPos`, `WindowFromPoint` (`target_at`), `IsPassword` frames (`secure_fields`) | core `draw.rs` (parser, limits, placements, board, layout, hit test, secure covers, panels, answer text), `session.rs` (draw/clear/point, Copy, Insert, Esc clear, `draw.event`), `win/overlay.rs` |
| Client state, instant commands | `GetCursorPos` through the display's scale (`pointer_points`), `GetForegroundWindow` + start time; sent every 0.5 s only on change | `pointer.rs`, `win/desktop.rs`; core `session.rs` (`publish_state`) |
| Confirmations | `confirm.request` → Now/Cancel prompt with a countdown in the Ask and Status windows (`Enter`/`Esc`); timeout, Esc twice, Stop and disconnect deny | core `session.rs` (`PendingConfirm`), `safety.rs` (`confirm_wait`); `agent.rs`, `app.tsx` |
| Held keys and buttons | what the agent holds (`hold control`, `hold mouse`) is tracked and let go of on Esc twice, takeover, `release all`, a `SendInput` that Windows cuts short (including a character left half typed) and exit; `computer.input.nack` lists what was released | core `plan::Held`, `Input::release_all`; `keys.rs` |
| Esc twice, takeover | `WH_KEYBOARD_LL` and `WH_MOUSE_LL` on their own thread, never swallowing input; the session polls them between brain messages and before every command; if the hook loop fails (`GetMessageW` returns -1) the session stops as if Esc was pressed twice | `hooks.rs`, core `safety.rs`, `session.rs` (`poll_user`) |

Esc twice stops the session in every mode. Takeover (user input interrupting
the agent) applies while commands run or the agent holds a key or button,
and not in background or guide mode, as in the macOS app: the rest of the
batch never runs and held keys are let go.

Esc twice may not reach Freefall while a window running as administrator
has focus: Windows does not pass input meant for an elevated window to a
non-elevated process's hooks. Click a normal window first, or close the
terminal running `freefall-windows`. The client says so before the first frame.

Drive mode is opt-in on Windows: the tray's **Allow Drive mode** (or
`--drive-consent` on the CLI) is required, and without it the mode is refused,
never quietly a dry run. The drive fixes above are tested with fakes on any OS;
the real backends on a Windows desktop are exercised by `tests/e2e_windows.rs`
(Esc twice and the hooks have run there; Drive moves the real pointer, so the
tray's Drive is for an interactive desktop). The headless CLI denies every
confirmation; the tray app shows Now and Cancel.

The session sends `platform: "windows"` in `session.create`, so the brain plans
ctrl shortcuts (`cmd` is the Windows key there), the safety gate confirms
Shift+Delete and checks other combos for risk, and typed text goes through
the Windows shell deny rules.

Coordinates: the client is per-monitor DPI aware (v2). Displays report their
rect in global points and their own scale (`GetDpiForMonitor`), so a 150%
monitor and a 100% monitor share one coordinate space; the session sends
those points in `session.create`, plans regions, keep and hide rects in
points, and the Windows client converts them to pixels (`pt × scale`) at grab
time. Windows report their rects in global points too (the physical-pixel
rect converted through the monitor showing most of the window). Whole-display
sharing captures the picked display (`--display N`, the tray picker or the
setup page; default 1, the primary monitor). In Private mode `--private APP`
binds the topmost visible instance of that app. Monitors are re-read for
every frame: when one is added, removed, moved, resized or changes DPI the
capture streams close and a fresh one opens for the next frame; if the picked
display is gone the session gets no frame and never captures another display.

Frame change gate: the core gate (`clients/core/src/gate.rs`, the same
256×160 luma grid, threshold 6 and changed rect in frame pixels as the macOS
app) runs on every captured frame after downscaling. A frame with no change
is not sent (`Change::Quiet`); the first frame after a change carries the
changed rect in `changed_rect`, and a frame changed after more than 1 s
carries an empty rect as a heartbeat (the same picture). `--exclude-app NAME`
(repeatable) or the `exclude=` setting hides those apps: their visible
windows are blacked out in full-screen frames, and in Private mode an
excluded or vanished target stops sharing (the tray shows "Sharing stopped"
and why) instead of being sent.

## Tests

```
make test-windows      # every decision above, on any OS
make check-windows     # the real backends type-check for x86_64-pc-windows-msvc, warnings denied
make test-clients      # plus the real brain: tests/brain_platform.rs checks ctrl is planned for this client
```

`packaging/check-msi-tray.ps1` is the clean-install proof on an interactive
Windows 10 22H2 or Windows 11 x64 desktop. It installs the MSI, checks the
Start menu shortcut and the staged page, launches it, reads the first-run
explanation, checks the Agent page's model picker names who receives data and
its Share pickers (Whole screen, shares display 1) and its Input mode
picker (**Drive** waits for **Allow Drive mode**), **Pointer speed**,
**Ask before acting** and the **Drawing** toggles (turning drawing off
disables their visibility), that Continue waits for the disclosure to be accepted, steps through the
Permissions and Voice tabs (hold-to-talk keys, the microphone picker,
on-device speech models and their state, spoken replies off by default,
then turned on for a test reply and off again) and picks another
model to see the new recipient ask again, runs the offline Demo, proves one
tray instance, typed Ask, Status, Stop, Retry and Quit, checks Demo makes
only loopback connections and the status summary shows its sharing scope
(`Sharing: Stays on this PC`), starts a separate brain to prove it is used but
never owned, runs the installed CLI, and uninstalls. The dialogs are driven over the WebView2
DevTools protocol on a loopback port (`FREEFALL_UI_BROWSER_ARGS` adds
`--remote-debugging-port=9222` to the app's own WebView2 switches for that
run): the script reads the page text and clicks and types in its controls.

```
powershell -NoProfile -ExecutionPolicy Bypass -File clients/windows/packaging/check-msi-tray.ps1 `
  -Msi clients/windows/packaging/out/Freefall-0.2.0-x64.msi
```

The `msi` CI job runs it after building the MSI. It needs the interactive
runner desktop (the same one the Rust Windows E2E tests use).

`tests/e2e_windows.rs` runs on a real Windows desktop only (the
`windows-latest` CI job sets `FREEFALL_WINDOWS_E2E=1`): it starts the brain
with a scripted fake model and the fixture app (`src/bin/fixture.rs`: a Name
field, a Password field holding a known secret, a button), binds to the
fixture in Private mode, types into the field and presses the button through
UI Automation, and checks that the fixture saw the press, the secret never
appeared in any tree, every read and frame was the fixture's, a full-screen
frame is a JPEG of the primary display, the user's pointer and the foreground
window stay where they were throughout Background, and the hooks turn the
user's Esc twice into a stop while ignoring the agent's own tagged Esc.

Local screen OCR and Set-of-Mark markers have their own tests:
`win::ocr::tests::local_ocr_reads_a_synthetic_canvas_and_maps_mixed_dpi_boxes`
runs Windows.Media.Ocr on a GDI synthetic canvas encoded as JPEG, maps the
box at 150% mixed DPI (1280x800 px of 853.33x533.33 pt) to global points
and back, checks the red numbered badge on the marked copy and the untouched
JPEG with no marks; `tests/session_fake.rs` proves full-screen and
Private-fallback OCR tables, password-field skipping, clicking an OCR box
centre, refusing `type`/`focus` on OCR text and markers matching the table
numbers. `cargo test --locked -p freefall-windows --lib` ran 172 tests on the
Windows 10 22H2 PC, and the OCR test ran with `--nocapture` and no skip.

The new decisions have unit tests on any OS: `--drive-consent` and the
mode rules (`runner.rs`), open resolution on Windows paths (`open.rs`),
the pointer lane and display scale (`pointer.rs`), UIPI integrity levels
(`integrity.rs`), the pointer speed setting (`tray.rs`), the status and mode
line and the confirmation prompt (`agent.rs`, `win/tray.rs` tests), and the
session tests for open, clipboard copy, confirmations (Now/Cancel, a timeout,
Esc twice), `client.state` (only on change, never another app's name),
select-all replacement and disconnect releasing held input
(`tests/session_fake.rs`). Drawings have their own tests: parsing, limits,
placements, mixed-DPI panels and clipping, the board, secure fields, hit
testing, colours and ink pacing (`draw.rs`), the draw/clear/point lines
(`lines.rs`), and in `tests/session_fake.rs` a Guide scenario with zero
posted input, drawings refused over password fields and while paused, the
board limits, Copy and Insert through the private target and mode rules,
element drawings and the capabilities. Voice has its own tests: audio
levels and the distinct microphone and brain-error lines, the model
catalog, status parsing, removal errors and the download/cancel/remove
state machine (`voice.rs`), talk-key chords filtered out of the monitor
while Ctrl+C, a plain Ctrl tap and Esc while talking still go through
(`hooks.rs`), settings defaults and the round trip (`tray.rs`), the status
voice note (`agent.rs`), and in `tests/session_fake.rs` audio frames (odd
bytes trimmed, levels on the rings), the release pointer, spoken replies
off by default and on, the test reply, distinct microphone start errors
with typed Ask still working, an empty push to talk, every brain audio
error, spoken and typed requests sharing one session without dropping a
running task, and the talk key ignored after Esc twice. The real Windows
probes
(`win/probe.rs`) check the integrity read on the PC; the overlay and
`secure_fields`/`target_at` type-check for Windows and are driven on the
installed app's Agent page by the proof below.

## What has run on real Windows

On a Windows 10 22H2 (build 19045) x64 desktop, `cargo test --locked
--manifest-path clients/Cargo.toml -p freefall-windows` passes the
OS-neutral decisions and `tests/brain_platform.rs`; the four desktop tests
in `tests/e2e_windows.rs` skip until `FREEFALL_WINDOWS_E2E=1` is set.
`packaging/build-msi.ps1` built `Freefall-0.2.0-x64.msi`, and
`packaging/check-msi-tray.ps1` passed its clean-install proof there:
install, Start menu shortcut, first-run explanation, the Agent page's
model picker naming the recipient, Continue waiting for the disclosure
(and asking again when another model names a new recipient), the
Permissions and Voice tabs, no-key Demo, one tray instance, typed Ask and
Status, Stop, Retry, Quit stopping only its own brain child, a separate
brain used but never owned, the installed CLI and uninstall. The proof
passed again on the rebuilt MSI with the Motion-assisted page (sha256
`5A331756F45079D9C3AF3999947E505CE33AB1AC4CBA3FFC0371A961A013ADDC`): the
lens sliding between the onboarding tabs, the page arrivals, the voice
switch and the status dot all went through the same eight steps. The proof
passed again on the MSI with display sharing, the tray picker, change-gated
frames, exclusions and Private-mode checks (sha256
`2FC63785C0E8BFC6382DFFD25E6E7364242E679F1D183004599ADE78C8FAF932`): the
onboarding Agent page's Share pickers (**Whole screen**, shares display 1)
and the status summary's sharing scope line (`Sharing: Stays on this PC`),
with the new unit tests for the scope line, the exclusion and running-app
lists, `blacken` and the settings round trip, all went through the same
eight steps. The proof passed again on the MSI with the input modes
(sha256 `452161FE79D1ED00DC1363B208F26B376938DE17526D8B012FA59CDC4CAEDC39`):
the onboarding Agent page showed **Input mode** with **Dry run** planning
only, **Drive** disabled until **Allow Drive mode** was turned on and
disabled again when it was turned off, **Pointer speed** and **Ask before
acting: On**, through the same eight steps. On that PC the core tests (29
unit, 6 brain, 24 session and 3 spec tests), the 84 Windows library
tests (open on Windows paths, the pointer lane and display scale, UIPI
integrity, the pointer speed and confirmation settings, the mode line and
the status prompt), clippy with warnings denied, rustfmt, the UI typecheck
and the pytest and ruff checks all passed. The proof passed again on the MSI
with drawings, the companion and answer cards (sha256
`A7D0CC20FC12694C799825FE1EF9CE975D5B057D9FCEE4F521F9D6FC1A458204`): the
onboarding Agent page showed **Drawing** with **Let Freefall draw on my
screen: On** and **Let the model see its drawings: On**; turning drawing
off disabled the visibility toggle and turning it back on enabled it
again, through the same eight steps. On that PC the core tests (38 unit
tests including the draw module, 6 brain, 30 session and 3 spec tests), the
85 Windows library tests (the drawing settings round trip and the
password-field rect mapping), clippy with warnings denied, rustfmt, the UI
typecheck and the pytest and ruff checks all passed. The proof passed again
on the MSI with voice, push to talk and spoken replies (sha256
`451A0E8A296E75C0E27A3D87FCFA5E879155BB0A6F2254DA89AA81938011B30F`): the
onboarding Voice page showed **Hold to talk** (**Ctrl+Space**), **Microphone**
(**System default**) with **Open microphone settings**, **Speech to text**
with **Parakeet v3**, **Canary 180M Flash**, **Whisper Small**,
**Whisper Turbo**, **Whisper on this PC** and **Cloud**, the on-device
models reading their state from the bundled brain's `speech-model status`
(Download when missing), and **Also speak replies** off by default; turning
replies on showed **On this PC**, **OpenAI** and **Play a test reply**
(clicked, one sample line spoken by the on-device voice), choosing **OpenAI**
listed the cloud voices (**Alloy** … **Shimmer**) with its key note, and
turning replies off again hid them, through the same eight steps. On that
PC the core tests (44 unit tests including the voice module, 6 brain, 36
session and 3 spec tests), the 89 Windows library tests (the voice settings
round trip, the speech-model command arguments, the talk-key chord filter
and the status voice note), clippy with warnings denied, rustfmt, the UI
typecheck and the pytest and ruff checks all passed. The MSI's brain ships
the `local-stt` extra (onnxruntime 1.23.2, onnx-asr 0.13.0, numpy 2.5.5)
and the build imports them before packaging. The proof
drives the WebView2 pages over the WebView2 DevTools
protocol on a loopback port the tray app adds for that run
(`FREEFALL_UI_BROWSER_ARGS`), and reads the installed CLI's output, so it
does not need the .NET UI Automation client-side providers. The machine
needs the WebView2 Evergreen runtime (here 159.0.4402.55).

The proof passed again on the MSI with the Live preview (sha256
`0CF6E6ECBD43A868C407391C4B3715A45DED63CF2936ACF87D3266B5AD27E4A3`): the
onboarding Voice page showed **Gemini Live** and **OpenAI Realtime** with the
Live note, and the Demo's Ask page showed the **Live** row with **Sharing:
Stays on this PC** and **Microphone: off**; clicking the Live switch turned
it on (**Mic on**, **fixture · 1 fps**, **Live: fixture · 1 fps**,
**Microphone: on (Live)**), clicking it again turned it off and closed the
microphone, and clicking it once more reconnected Live before turning it off
again, through the same eight steps. On that PC the core tests (44 unit tests
including the voice module, 6 brain, 40 session and 3 spec tests), the 93
Windows library tests (the Live provider settings, the worker's refusal
while local-only speech is on and while the disclosure does not cover the
Live company, the voice settings round trip and the speech-model command
arguments), clippy with warnings denied, rustfmt, the UI typecheck and ruff
all passed; pytest on the new Windows and bench tests passed (37 tests; the
11 proxy tests in `tests/test_live.py` need `python-socks`, which the
development Python on that PC does not have, while the MSI's brain ships
python-socks 3.2.2). `freefall bench live` also ran on Windows through the
Windows fixture and `freefall-windows.exe --stay`, three runs of each mode
with the scripted models (`--planner fake:fixture --live-provider
fake:windows-fixture`): 3/3 (100%) verified in both modes, with Live at
847 ms median speech end to first action (p95 848) and 1668 ms to verified
(planner 223 and 416 ms), a 947 ms capture to model response (planner 79 ms)
and 405 ms model response to input posted (planner 166 ms), 41.8 frames to
the model per minute (planner 37.0), and the frame guard checked 17 Live
and 9 planner frames with none held or blocked.

The proof passed again on the MSI with the task history, memory, per-app
notes and configurable shortcuts (sha256
`1086E5BCAB15F3DC4C6472229F7435624DD5E3DB4EE54198A75B4204F780E00B`): the
Ask page's **Recent** list showed the finished Demo task (**Find the most
obvious button**), and its **History** window listed the task under
**Today** with the six clocks (**See**, **Send**, **Think**, **Act**,
**App**, **Check**), a search field named **Search tasks**, **Replay in
Dry-run** and **Copy log** enabled and **Close**; the **What is sent** page
showed **Memory** on by default (**Nothing remembered yet.**, **Clear
memory**) and **Notes for one app** (**No app notes yet.**, **Choose a
running app**, **Add note**); the Voice page's **Push to talk (hold)**
(**Ctrl+Space**), **Open the command box** (**Win+Shift+Space**) and **Also
stop with** (**None**) recorders waited for keys on **Change**, cancelled
on **Esc**, refused **Ctrl+Space** for stop (`Ctrl+Space is already a
Freefall shortcut.`), took **Ctrl+Alt+F9** (now with **Remove**) and let it
be removed, and **Remove** turned open off (**None**, read out as **None**)
until **Win+Shift+Space** was recorded again, through the same eight steps.
On that PC the core tests (44 unit, 6 brain, 43 session and 3 spec tests),
the 105 Windows library tests (the history book and memory store, the notes
parser, the shortcut presets and conflicts, the settings catalog keys),
clippy with warnings denied, rustfmt, the UI typecheck, ruff and pytest
(128 tests, including the Windows control end-to-end and the local MCP
bridge checks) all passed.

The proof passed again on the rebuilt MSIs, from the merge of upstream
0.3.0 (`67d3757`) into `windows-tray-msi` (0.2.0 sha256
`BF24D6B3FD7953C626779BDC1C181AE1A4B4BE4E5BC8EC4E2C5974891967EDCC`,
0.3.0 sha256
`15AEC6753A672C5B595D2B0122B3783E9A825E1CBAAF7AA0ECE7828486349DA0`):
`clients/windows/packaging/check-msi-update.ps1`, through its nine steps,
run from a PowerShell 7 window. With no update key shipped, **Check for
Updates…** showed the prompt that names the releases page and sent
nothing; the daily check made no request in 36 s while off, then, with it
on, asked the fake GitHub once and showed the Ask note (**Download…**,
**Later**) without downloading anything; **Download** verified the MSI
against the signed manifest and SHA-256 from a throwaway Ed25519 key, and
on **Restart** with a task running the prompt said **Stop the current
task first. Freefall restarts to install the update.** in the same window;
once the task was stopped, **Restart** closed the app, installed 0.3.0
through msiexec, kept the installed 0.2.0 MSI as Freefall-previous.msi,
wrote the update state and started the new build, whose brain confirmed
the update (a launch counted, healthy, no rollback offered); with the new
build's brain failing twice, **Go back to Freefall 0.2.0?** uninstalled
0.3.0 by its product code, installed the kept 0.2.0 MSI, cleared the
state and the kept MSI and started the app again; a bad release signature
was refused without downloading or installing anything; and the final
uninstall left no installed app, Start menu entry or product behind.
`check-msi.ps1` passed its install check on the 0.3.0 MSI,
`check_msi.py tables` reported the package complete, and
`check-msi-tray.ps1` passed its eight steps on the 0.2.0 MSI. The first
run after the merge found two bugs, both fixed: started from a PowerShell
7 window, the tray app inherited a `PSModulePath` naming PowerShell 7's
modules first, and Windows PowerShell 5.1 could not load PowerShell 7's
`Microsoft.PowerShell.Security`, so `Get-AuthenticodeSignature` was not
found and the unsigned MSI and app read as broken signatures (the checker
and the install helper now start 5.1 without `PSModulePath`); and a Quit
that arrived while a dialog's WebView2 was still being created (its
message pump holds the tray borrowed) was lost (it is posted again until
the tray is free). On that PC the core tests (81 unit, 10 brain, 51
session and 4 spec), the protocol tests (3 unit and 5 spec), the 167
Windows library tests (the updater's versions, decision table, manifest
parsing, trust rules, state and rollback, the product code lookup, the
helper's arguments and the deferred tray commands), clippy with warnings
denied, rustfmt, the UI typecheck and pytest (152 passed) all passed.

Still first tested on a real desktop by `FREEFALL_WINDOWS_E2E=1` (the
`windows-latest` CI job): capture (monitor and per-window, the first-frame
wait, resize handling), the WIC JPEG settings, the UIA cache request and
pattern calls (including the new TextPattern select-all and ValuePattern
replacement), posted background messages and the assertion that the
fixture keeps the pointer and the foreground window where they are,
SendInput with the pointer lane, the hooks, and the fixture's element
numbering; the integrity refusal against a protected target is first
tried there too. The OS-neutral modules listed above are fully tested on any OS.

## Windows CI coverage

The [CI workflow](../../.github/workflows/ci.yml) runs Clippy and the Rust
client tests on a Windows runner, then the desktop end-to-end tests against
the fixture app: capture, UI Automation and the hooks. The separate `msi` job
builds the installer, proves the tray app and the built-in updates on the
runner's desktop, then installs, checks and removes it.

Try the release on your own setup and report differences, especially for
particular apps, Windows versions and display configurations.

## Packaging

`packaging/build-msi.ps1` builds `Freefall-<version>-x64.msi` (WiX 5, pinned):
the release CLI and tray app in `bin\` (added to PATH), the tray dialogs'
page in `bin\ui\` (Node.js builds `clients/windows/ui` with `npm ci`,
`npm run typecheck` and `vite build`), the Inter typeface in `bin\fonts\`
with its OFL licence, the python.org Windows embeddable Python in
`brain\python\` (version and SHA-256 pinned in the script), the brain and its
dependencies next to it, `freefall-brain.cmd` to start it on loopback, and
`freefall.cmd`. A Start menu shortcut launches `bin\freefall-tray.exe`, the
tray app (one instance per signed-in user, with typed Ask, Status, Retry,
Stop and Quit), while `freefall.cmd` starts the brain and asks for tasks in a
terminal. Only `bin\` goes on PATH, so `bin\freefall-brain.cmd` runs the
brain launcher one folder up: `freefall-brain.cmd` (arguments pass through,
e.g. `--port 8799`) and `freefall-windows` both work by name in a new
terminal (public #1105).

- **Started by hand.** `freefall-windows` run from a terminal, without
  `--fake`, starts the bundled brain itself when nothing listens at `--brain`
  (public #1213: it used to stop at "connection refused"). It finds the brain
  one folder above its own `bin\` (`brain\python\python.exe`), runs it the
  way `freefall-brain.cmd` does on the `--brain` port, waits up to a minute
  for it to listen, prints its notes (a missing model key, for one), and
  stops it when the run ends; the brain also exits when the client's pipe to
  it closes. If the brain exits before it listens, never listens, or dies
  during the run, the error ends with the brain's own output, one `brain:`
  line each. `--fake` never starts one (it is the Start menu entry's check),
  and a client outside an install adds how to start a brain to "cannot reach
  the brain".

- **The brain proves it is ours.** A brain the client or the Start menu entry
  starts gets a fresh 32-byte owner token in `FREEFALL_OWNER_TOKEN` (the
  entry makes it with the bundled Python). Every client run sends a fresh
  nonce and HMAC-SHA256(token, "freefall owner app\n" + nonce) in
  `session.create` and needs HMAC-SHA256(token, "freefall owner brain\n" +
  nonce) back in `session.created`: the Mac app's handshake. Until then the
  client acts on nothing the brain sends (no command, element table or
  confirmation reply), and without it the run stops with "brain not
  verified" before any frame. The token never crosses the socket. If another
  program (not a Freefall brain) holds the asked port, the client starts its
  brain on the next free one, up to 10 ports on. A brain started by hand
  (`freefall-brain.cmd`, no token) is used as it is, and the run prints
  "brain not verified: this launch did not start the brain".

- **A second launch.** A brain started with a token serves only the
  Freefall that started it. A second Start menu launch, or
  `freefall-windows` in a terminal, while that brain runs is refused by
  it: the client says "another Freefall is running ... Close that Freefall
  first (on Windows, the "Freefall brain" window on the taskbar)" and exits
  3, and the Start menu entry prints "Freefall is already running" at once
  instead of waiting a minute for a second brain that cannot get the port.
  If the first launch's brain window was closed, `freefall-windows` starts
  its own brain with a fresh token.

- **Keys and hosted services.** The brain the client or the Start menu entry
  starts keeps the keys set in the shell (that is where the planner's key
  lives on Windows), but runs with `serve --only-named-hosted`: the safety
  check and speech-to-text use a hosted model only when you named one
  (`decider` / `stt` in the brain's config file, `FREEFALL_DECIDER` /
  `FREEFALL_STT`, or `--decider` / `--stt` to `freefall-brain.cmd`).
  Otherwise the safety check is the offline `local` checker and push to talk
  is off, even with `OPENAI_API_KEY` set, and the brain prints a `note:`
  saying so (public #1250). Every run then prints which hosted services the
  brain sends the screen, text or audio to, from its `session.created`, for
  example `hosted services the brain sends screen, text or audio to:
  Anthropic (planner)`. A self-hosted server is named when its
  `FREEFALL_<VENDOR>_BASE_URL` in this shell is not loopback; an
  OpenAI-compatible server without one is named as "set in the brain's
  config". `freefall-brain.cmd` run by hand does not add the flag.

- **What a user sees.** The installer shows the license, its progress and a
  last page that says where Freefall was installed and that it is in the
  Start menu (WiX's UI extension, pinned to the WiX version). The Start menu
  entry "Freefall" (all users) launches `bin\freefall-tray.exe`, the tray
  app: its dialogs are WebView2 pages hosting the React UI from `bin\ui`, and
  it starts its own brain through `freefall-brain.cmd` unless one already
  answers. The installed `freefall.cmd` opens a terminal: it first says that
  the Windows preview plans each task and shows what it would do, and does not
  click or type yet. It starts the brain in its own minimized window through
  `freefall-brain.cmd`, unless a brain already answers. It waits up to a
  minute for the connection check to pass (`freefall-windows --fake` with no
  task: fake backends, so the check installs no input hooks and captures no
  screen), then asks for tasks and runs each one with `freefall-windows` in
  dry-run. `cmd.exe` runs both launchers, so no new program ships for them;
  the build writes them with CRLF line ends. Apps and features lists Freefall
  with links to the project and its issues, and removes it.
- **Package check.** Before installing anything, the `msi` CI job and the
  release job run `scripts/ci/check_msi.py tables` on the built MSI. It reads
  the MSI's own database and fails unless it ships `freefall.cmd`, both
  `freefall-brain.cmd` copies, the client, the tray app, the brain's
  `python.exe` and `LICENSE.txt`, the Start menu entry running
  `bin\freefall-tray.exe`, the PATH entry, the setup pages and the upgrade
  code. The v0.2.0 MSI had no launchers, no Start menu entry and no setup
  pages (public #1440, #1462). The same script runs locally with msitools:
  `python3 scripts/ci/check_msi.py tables <msi>`.
- **No Visual C++ runtime needed.** The client links the C runtime in
  (`+crt-static`): a clean Windows has no Visual C++ runtime, and the
  v0.2.0 client needed `VCRUNTIME140.dll`. The CI runners have that runtime,
  so the build checks the client's imports (`check_msi.py imports`) instead.
- **Install check.** The `msi` CI job and the release job run
  `packaging/check-msi.ps1` on the runner after the build. It installs the
  MSI silently and checks the Apps and features entry (name, version,
  publisher, uninstall command), the Start menu entry and its target
  (`bin\freefall-tray.exe`), the installed files, that the installed brain
  imports, and, with the PATH a new terminal gets, that `freefall-brain.cmd`
  and `freefall-windows` are found by name and the brain starts by name.
  Then it uninstalls and checks that the entry, the Start menu entry and the
  folder are gone. The `msi` job also proves the tray item itself on the
  runner's desktop with `packaging/check-msi-tray.ps1` (the Start menu
  shortcut, the first-run page, Demo, Ask, Status, Stop, Retry, Quit, the
  separate brain, the installed CLI and uninstall) and the built-in updates
  with `packaging/check-msi-update.ps1`.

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
  setuptools. The Windows lock ships the `local-stt` extra on Windows too, as
  the DMG does (onnxruntime, onnx-asr, numpy, and pyreadline3, which
  humanfriendly requires on Windows), `pip check` proves the set holds, and
  the build imports the speech runtime before packaging, so the on-device
  speech runtime ships in the MSI.
- **Only what the brain runs,** as the macOS DMG does (`PRUNE_SITE` in
  `scripts/dmg_brain.py`). setuptools is left out after the build: its
  unsigned launchers would ship, and its `distutils-precedence.pth` would run
  at every brain start. Of pywin32 only what mcp imports stays: `pywintypes`,
  `win32api`, `win32con` and `win32job` (with `_win32sysloader` and the
  pywintypes DLL). Pythonwin, COM, ISAPI, the service host, the demos, tests,
  headers and the other extension modules are left out. The build, and the
  install check on the installed copy, import these modules and fail if they
  do not load.
- **Still unsigned:** the client, the tray app and the compiled parts of some
  dependency wheels (cffi, cryptography, msgpack, pillow, pydantic-core,
  pywin32, rpds-py, websockets). The build prints them; Smart App Control
  judges those by reputation.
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
on every pull request, with Python 3.13 as the host, then proves the tray app
and the built-in updates on the runner's desktop.

```
pwsh clients/windows/packaging/build-msi.ps1 -HostPython python
```
