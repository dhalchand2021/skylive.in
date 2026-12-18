# Windows port: handoff notes

Where the Windows tray app stands and what comes next, so a fresh session can
carry on. Read this first, then `clients/windows/README.md` (user-facing
behaviour) and `git log` on this branch.

## Where the work lives

- Fork `13pathak/freefall`. The work is on branch **`windows/tray-app`**.
  - At the user's request the fork's **`main`** was moved up to that branch.
    Both point at the same commit (`a58b2a5` when these notes were written).
  - Commit on `windows/tray-app`, then push it to both:
    `git push origin windows/tray-app` and
    `git push origin windows/tray-app:main`.
- Upstream is `walidboulanouar/freefall`. Its **0.3.0** release is merged in.
  - No pull request has been opened there.
  - The user wants one only after the remaining Drive tests pass, and only
    with their go-ahead on the title and text.
- Commit as the GitHub noreply address (GitHub refuses pushes that expose
  the private email). Set it in the clone's local git config before the
  first commit.
- If upstream is added as a remote, disable pushing to it:
  `git remote set-url --push upstream DISABLED`.
- To start a new session, clone the fork:
  `git clone -b windows/tray-app https://github.com/13pathak/freefall.git`.
  The checkout path may be long, so run `git config core.longpaths true`.

## Working with the user

- The user often talks over a voice call. Give **short, numbered steps**:
  one action per step, and say plainly what they should see.
- Answers that belong to the user stay the user's:
  - the "Let Freefall drive?" dialog
  - the "Freefall: share your screen?" box
  - the Allow / No prompt in real use

  Scripts may drive the tray for a test only when the user asks for that
  test to be run by script.
- Shut down any brain started with Drive allowed when a test ends.

## How Freefall fits together (short)

- The **brain** (Python, `freefall serve`) plans with a model, checks safety,
  and talks to clients over a loopback WebSocket,
  `ws://127.0.0.1:8765/v1/session`. The protocol is
  `protocol/freefall-protocol.v1.json`.
- **Clients** capture the screen, report state, and carry out input. macOS is
  the main one (Swift, `app/`). Windows and Linux share the Rust core in
  `clients/core`, with the wire types in `clients/protocol`.
- **Modes**:
  - Dry-run: shows what it would do.
  - Background: posts window messages to one app; the pointer never moves.
    Since 0.3.0 it needs a Private app.
  - Guide: points and explains, never acts.
  - Drive: real mouse and keyboard through SendInput.
- The run flow is `runner::run_request` in `clients/core/src/runner.rs`.
  Typed text and voice share it, in this order:
  1. Connect.
  2. Prove the owner, if there is a token.
  3. Consent before the first frame.
  4. Send the first frame.
  5. Send the request: text, or streamed audio.
  6. Wait for the task.
  7. Print the results.

## Build and test setup on this PC

- Rust stable via rustup, plus the VS Build Tools (C++ workload). The repo
  pins Rust 1.98.1, but the pinned toolchain has not been run here; stable
  1.100.1 was used.
- Set `CARGO_TARGET_DIR=C:/ft`: the checkout path is too long for MAX_PATH.
  Binaries land in `C:\ft\debug\`, for example `freefall-tray.exe`.
- The brain's venv is `C:\ft\venv`, with the brain and the `local-stt` extra
  installed. The Parakeet speech model is installed.
  - It is an editable install of whichever checkout last installed it.
  - The venv was made with uv and has no pip. In a new clone, reinstall it
    from the repo root:
    `uv pip install --python C:/ft/venv/Scripts/python.exe -e ".[local-stt]"`.
    Otherwise the brain runs old code (or none, once that checkout is gone).
- Commands (Git Bash). All passed at `a58b2a5`:
  ```
  export PATH="$HOME/.cargo/bin:$PATH" CARGO_TARGET_DIR=C:/ft FREEFALL_PYTHON=C:/ft/venv/Scripts/python.exe
  cd clients
  cargo fmt --all
  cargo clippy --locked --workspace --all-targets -- -D warnings
  cargo test --locked --workspace --no-fail-fast
  cargo build --locked -p freefall-windows --bins
  cargo check --locked -p freefall-linux --all-targets --target x86_64-unknown-linux-gnu
  ```
  - The last command checks the Linux client's shared-core edits. It needs
    `rustup target add x86_64-unknown-linux-gnu`.
  - The `unused workspace dependency freefall-gate` warning comes from
    upstream.
- A running `freefall-tray.exe` locks its exe: quit it (tray icon > Quit, or
  kill it by pid) before rebuilding.

## Running it for real

- The Gemini key is in the **user** environment variable `GEMINI_API_KEY`.
  Never print or paste it; read it into the process environment only.
- Brain (PowerShell), Gemini planning plus local Parakeet speech:
  ```
  $env:GEMINI_API_KEY = [Environment]::GetEnvironmentVariable("GEMINI_API_KEY", "User")
  C:\ft\venv\Scripts\freefall.exe serve --provider gemini:gemini-3.1-flash-lite --decider structured:gemini:gemini-3.1-flash-lite --stt parakeet:v3 --runs-dir C:/ft/brain-runs
  ```
- **The tray starts its own brain** (since next step 1) when nothing listens
  on 8765, so the command above is only for a brain run by hand.
  - It finds the venv through the user variable
    `FREEFALL_PYTHON=C:\ft\venv\Scripts\python.exe`.
  - Its planner, checker and speech model come from
    `~/.config/freefall/config.toml` (the same choices as the flags above,
    plus `runs_dir` and `log_sessions = true`).
  - It proves the owner token, so the log says "brain verified" and Drive
    needs no config file. It stops when the tray quits.
- `C:/ft/brain-drive.toml` (`drive_allowed = true`) is only for Drive with a
  brain run by hand. While a brain runs with it, any local client that asks
  gets Drive, so stop that brain when the test ends.
- Tray: run `C:\ft\debug\freefall-tray.exe`.
  - Hold Ctrl+Shift+Space and speak. A tap opens the Ask window.
  - Type a request in the Ask window.
  - Put `notepad` in the Private box: Background and Drive tests use it.
- The user's screen-sharing consent is saved in
  `%USERPROFILE%\.freefall\client-consent.json`. The recipients are Google
  (planner, safety check). The box asks again only if they change.
- Diagnosing a run: the brain writes one JSONL per session in
  `C:\ft\brain-runs`. Its `turn_done` lines hold the planner's exact
  commands (`hold shift`, `type "..."` ...).
- Scripted checks: the tray's controls can be driven with SendMessage.
  - Control ids: request edit 101, private edit 102, log 103, Stop 104,
    mode radios 110 to 113 (Drive is 113), Allow 120, No 121,
    Go = IDOK (1).
  - Read the log with WM_GETTEXT on control 103.
  - Bring Notepad to the front first: tap Alt with keybd_event, then
    SetForegroundWindow. Drive with a Private app refuses keys unless that
    app is in front.
  - An Esc injected with keybd_event is untagged, so the hooks treat it as
    the user's.
  - Read Notepad's text with UI Automation (the Document's TextPattern).

## What is done (oldest first)

1. `f7a3670`: the tray app, the talk shortcut, the Ask window (excluded from
   screen capture), and brain auto-start. Then `545feaf`: quoting for brain
   start, Stop, and a guard against worker crashes.
2. `d58682f`, `555cf42`: push to talk.
   - WASAPI microphone at 24 kHz mono PCM16; a tap or a hold of the shortcut.
   - What the brain heard is shown in the log ("heard: ...").
3. `abdd161`: Background typing reaches Windows 11 Notepad. Posted WM_CHAR
   now goes to the app's single text box (`winlist::only_text_box`), not its
   top-level window.
4. `535b0a5`: in Private mode the client reports the target's focused
   control (`client.state ax_focus`, via UI Automation), so the safety gate
   allows typing text with spaces.
5. `44273f0`: confirmation prompts. Risky steps show "Allow this step?" with
   Allow and No and a countdown.
   - No answer in 10 s is a no.
   - Allow ignores clicks in its first 0.7 s.
   - The core has a `Confirmer` hook; the command-line client still denies.
6. `262197c`: Drive mode, behind a "Let Freefall drive?" dialog.
   - The dialog asks once per tray run; the answer is never saved.
   - The window hides while driving.
   - Drive refuses input aimed at Freefall's own window.
   - `freefall-windows` (the command line) still refuses Drive.
7. `d805369`: fixes from the live safety test.
   - After Allow in Drive, the window hides and the app that was in front
     comes back before the step runs.
   - A deliberate mouse movement (3 moves within 0.25 s, `hooks::MoveBurst`)
     stops a line being typed, not only the next command.
   - A run the user stopped ends with "Stopped by you.".
8. `f000aa6`: Esc answers No while the Allow prompt is up. The session reads
   no input while it waits for the answer, so before this, Esc did nothing
   until the prompt timed out. Mouse movement does not answer, since it is
   how Allow is reached.
9. `93dee31`: merge of upstream **Freefall 0.3.0**.
   - Upstream brought:
     - consent before the first frame (`core/src/consent.rs`)
     - owner proof of the brain (`core/src/owner.rs`)
     - `freefall-windows` starting its own brain (`windows/src/brain.rs`)
     - Background needing `--private`
     - many fixes
   - Our voice, confirmer and Drive consent now sit on upstream's run flow.
   - The tray answers the consent step with its own Yes / No box
     (`win::tray::consent_gate`) and passes no owner token yet. Its log says
     "brain not verified", and session notes now start with "log:".
   - 0.3.0 had no tray, voice, prompts, focus reporting, Notepad fix or
     Windows Drive, so nothing of ours was duplicated.

Checked live on the user's desktop:
- Background typing in Notepad, before and after the 0.3.0 merge.
- After the merge, the consent box showed and the user said Yes.
- Voice push to talk.
- Confirmations: a timeout, No, the early-click guard, Allow, and Esc.
- Drive typing in Notepad after the user clicked Allow.
- Drive's safety stops (Private notepad, long typed lines of numbers):
  - Esc twice stopped the line mid-way ("interrupted: user input while
    typing", then "stopped: Esc pressed twice").
  - Moving the mouse stopped the line mid-way.
  - No key was left held down afterwards (GetAsyncKeyState over all keys).
- Held keys (run by script, at the user's request, with their Drive consent):
  - The request was "hold the shift key, then type hello world, then
    release shift".
  - The prompt showed "(held: shift)" with Shift really down.
  - Esc twice gave "Esc pressed, declined" and "stopped: Esc pressed
    twice", and Shift came up within 0.1 s.
  - Shift was also released every time a prompt timed out.

## What is next (agreed order)

1. **Owner proof in the tray.** Done, and checked live on 17 Dec.
   - `ensure_brain` in `win/tray.rs` now uses `brain.rs` pieces
     (`owner::place`, `brain::command`, `StartedBrain::start_until`) and
     passes the token to `win::run` / `win::run_voice`.
   - The brain Python is the MSI's bundled one, else `FREEFALL_PYTHON`
     (`tray::brain_python`). It starts with `CREATE_NO_WINDOW`, lives in a
     process-wide slot until Quit, and restarts if it died.
   - Checked by script: a venv brain started that way with a token gives
     "brain verified"; a wrong token is refused (exit 3).
   - First live try (17 Dec) hung for an hour after "brain verified", and
     Stop / Quit did nothing. Two causes, both fixed:
     - **Brain:** `exit_with_app` (cli.py) kept a blocking read on the stdin
       pipe. On Windows that stalls a DLL load in another thread: the speech
       preload's `import numpy` hung holding the import lock, so the first
       task did too (brain stuck at ~15 MB). Now Windows polls the pipe with
       `PeekNamedPipe` (`_windows_pipe_watch`). `freefall-windows`' bundled
       brain start had the same latent bug.
     - **Client:** writes to a brain that stopped reading blocked forever, so
       Stop was never polled. `transport.rs` now sets a 10 s write timeout
       (`WRITE_WAIT`), remembers a broken connection so nothing blocks twice,
       and a user's stop against a dead brain ends as a stop, not an error
       (`session.rs` `after_stop`, `poll_user`).
     - Tray: a brain that stopped answering is dropped and the next request
       starts a new one (`after_run`); Quit during a stuck task drops it too.
   - Checked live after those fixes (the user ran it, typed and voice):
     - The tray started the venv brain; every run logged "brain verified".
     - A second request reused the brain (no second "Starting" line).
     - Drive with no `--config`: "type hello world" by voice, Private
       notepad; Notepad's text read back as "hello world" (UI Automation).
     - Quit stopped the brain; ports 8765 to 8775 were free afterwards.
   - Known, not fixed: the brain's output during a run is not shown live (only
     its startup notes, or everything if it dies); with a moved port, the
     disclosure line and "No brain answered" still name 8765.
   - Python tests failing on this PC before and after these changes:
     `test_msi_paths` (2), `test_msi_rustflags` (2),
     `test_lines_parity_fixture`, `test_live_burst` (1 each). Run the suite
     with `USERPROFILE` pointing at an empty folder, or the user's
     `~/.config/freefall/config.toml` leaks into tests.
2. **The last Drive rails, live.** Done 18 Dec (tray, Gemini Flash Lite):
   - Full-screen Drive click: "click the Edit menu in Notepad" opened it.
   - Private notepad, "click the Windows Start button": the brain refused
     `press win` (private_refused) four times, then the tray refused
     `click` near the taskbar with off_target_window. Nothing outside ran.
   - **Found and fixed (`4451ae4`): UIPI drops input silently.** With a
     Notepad run as administrator in front, `press enter` came back ok=true
     and never arrived (SendInput reports every record sent). Drive now
     refuses a batch aimed at a window of a higher integrity level (keys:
     the window in front; pointer: the window under each point), and the
     typing watch checks between characters: "blocked_by_windows: ...".
     Retested live: a click on the admin Notepad was refused.
   - Secure desktop: a UAC prompt raised mid-typing (a script started an
     admin `cmd` once 2 new digit groups showed in Notepad; the user
     answered No) cut the batch: "SendInput was blocked part way (UIPI or a
     secure desktop); held keys released". No key left down.
   - Not testable live: release on exit (any user action to quit is a
     takeover first). Tested with fakes.

   Found on the way, not fixed (the user chose to look at them later):
   - **A misheard voice request drives.** In full-screen Drive the brain
     heard "Bom", the planner invented a task (`press win`, `type
     "notepad"`, ...), and the Start menu opened before the gate asked at
     `press return`. Agreed design, set aside on 18 Dec (the user wants
     voice to stay hands-free, so no OK on every request):
     - In the brain's `listen()`, before `start()`, Drive voice only: when
       the transcript looks off, do not start. Keep it pending (Hub-level,
       about 30 s) and say "Heard: ... Say yes to run it, or say it again."
     - The next utterance: "yes" / "okay" / "haan" runs the pending text;
       anything else replaces it (a correction); stop words still stop; a
       bare "yes" with nothing pending never reaches the planner.
     - "Looks off": a one-word request catches "Bom". It does not catch
       "type hello" heard as "I'm I am an alien" (5 words). The STT gives
       no confidence score. An "is this a sensible instruction?" check by
       the decider would, at about 2 s per spoken Drive request: the user
       has not chosen yet.
     - Use existing events (error / label) rather than new wire fields.
   - Full screen with 0 elements in the table: the planner opened Notepad
     through the Start menu instead of clicking the open one.
   - The planner pressed `ctrl+a`, `backspace` unasked (in a new tab it
     opened); the gate allowed it.
   - **Push to talk does not work while an admin window is in front.**
     Windows hides key state from a lower-level app, so a hold reads as a
     tap. Esc twice is affected likewise (the disclosure says so).
   - Scripts in this app's shell cannot use the tray's window handles
     (FindWindow returns 0; UI Automation shows the controls without
     patterns). Read results from `C:\ft\brain-runs` instead, and Notepad's
     text with UI Automation.
3. **Focus reporting without a Private app.** Code done 18 Dec; live check
   pending. Full-screen Drive frames now carry the front app's focus
   (`Accessibility::focus_front`; Windows: UI Automation's focused element
   when it belongs to the foreground window's process; nothing for
   Freefall's own window or an admin app). The brain already read
   `ax_focus` as "the frontmost app without a target". Other full-screen
   modes send none (they do not act).
4. **Installer.** `clients/windows/packaging` (Freefall.wxs) does not ship
   `freefall-tray.exe` yet. Add it, a Start-menu entry, and maybe start at
   sign-in.
5. Then, with the user's OK, a pull request to upstream (see above).
6. Smaller items:
   - Readable command lines in the log, not cmd ids.
   - Run the pinned toolchain and `make test-protocol`.
   - Full-screen clicks with Gemini Flash Lite often came back
     `stale_target`, and the first planner reply was slow (30 to 55 s).

## Gotchas met so far

- **Drive with a Private app needs that app in front** when the task starts.
  - "hold shift" and similar steps fail with `off_target_window` if the
    Freefall window (or anything else) is in front.
  - The user has to click into the app before holding the shortcut.
- **The safety gate may let rounds of typing through** without asking, and
  ask only later. A test that waits for the prompt must expect that.
- **While the Allow prompt waits, the session reads no input.** The tray
  watches Esc itself (`monitor::escape_count`).
- **Background without a Private app is refused** since 0.3.0. The tray's
  log shows the reason.
- **Windows 11 Notepad's text box is `RichEditD2DPT`.** Post characters to
  it, not to the top-level window.
- **`cmd start` needs raw arguments** (`raw_arg`) for the window title and a
  path with spaces. See `tray::brain_start_args`.
- **Ctrl+Space alone switches the input language** on many setups, hence
  Ctrl+Shift+Space.
- Once, "no visible window of an app named notepad" appeared while Notepad
  was open; a retry worked. Not investigated.
