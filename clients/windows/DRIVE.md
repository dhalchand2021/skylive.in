# Windows Drive

Drive mode posts real input anywhere on the desktop: tagged SendInput
records, the pointer moves, keys go down and up, text is typed. It is the
mode the macOS app ships; on Windows it ships behind an acting consent the
client asks on every run (`--act` answers it on the command line).

## How an acting run is guarded

In request order, every layer is independent:

1. **The acting consent** (core `consent::drive`): a typed word in the
   terminal on every drive run, never remembered. Refused before even the
   WebSocket connection opens.
2. **The brain's safety gate** (Python, `safety/gate.py`): the decider
   approves or refuses each planned command before the brain sends it
   (`--decider`, default `local`).
3. **The client's mode gate** (core `safety::check_mode`): acting commands
   in a mode that posts nothing, or drive without the consent flag, are
   NACKed (`bad_command`).
4. **The Windows input backend** (`src/win/input.rs`):
   - a modifier guard refuses the batch while the user holds a modifier;
   - the events are tagged with `EVENT_TAG` in `dwExtraInfo`, so the
     low-level hook (`hooks.rs`) can tell agent input from the user's;
   - `Client::poll_user` runs before every queued command, and a
     `TypingWatch` re-checks Esc, a takeover, a held modifier and the front
     window before each typed character (public #939);
   - what the agent holds is tracked (`plan::Held`) and released on Esc
     twice, a takeover, a failed post and exit (`release_all`, `Drop`);
   - in Private mode, `keys::require_on_target` keeps points and keys on
     the bound app's windows, checked before anything is sent.
5. **The consent to share**: the screen-recipients gate (`consent.rs`) is a
   separate question, remembered per recipient set in
   `~/.freefall/client-consent.json`.

## Notes from localdive (EschatiaLabs/localdive)

localdive is the other open-source voice-and-screen agent that acts on
Windows; its input stack was read end to end when drive shipped here.
What it does differently, and what this client takes or keeps:

- localdive injects input through **pynput**, which on Windows calls the
  same SendInput this client calls directly. It tags nothing: its agent
  input is indistinguishable from the user's to a low-level hook. This
  client keeps the tag and the modifier guard for that reason.
- localdive re-checks its kill switch between type groups (10 characters).
  `TypingWatch` here re-checks before every typed character, and `poll_user`
  before every command.
- localdive's `safety/policy.py` classifies buttons by the verbs on their
  labels (delete, send, pay, install, quit — in nine languages) and asks
  for a yes on each class. Freefall's client-side `ConfirmPolicy` plus the
  brain's decider cover the same ground model-side, where the control
  labels are visible to the planner; the label-verb table is worth a look
  if a client-side policy ever needs one.
- localdive gates each action on the **decision model's confidence**
  (`act_min_confidence`) and asks the user below it. The freefall analog is
  the decider's refusal (`safety/gate.py`), not a probability threshold;
  a client-side confidence floor would need the brain to share the score,
  which the protocol does not carry.

## Validating on a real Windows desktop

Every mechanism above is built and tested with fakes (`cargo test -p
freefall-client-core`, `pytest tests/test_drive_draw_and_turns.py`).

One command wraps the whole source-clone flow (start a brain when none
answers, build the client when the binary is missing, then run the task):

```powershell
cd clients\windows
.\drive.ps1 "open Notepad and type hello"
```

`.\drive.ps1 -?` shows the switches (`-Confirm ask` to be asked at each
confirmation, `-Private notepad` to stay inside one app, `-Loop` to keep
giving orders over the same brain until an empty line).

**Validated on a real Windows 11 desktop (2026-12-17)**: a drive run
opened Notepad and typed `hello` end to end — brain Kimi K3.1 Pro or
Nemotron Super VL over NVIDIA's hosted catalog, decider Nemotron 3.5
Decision 8B on the same catalog, `--mode drive --act --confirm-yes`.
Along the way the desktop run found and fixed two gaps this file's
checklist had not reached: a hand-started brain needs `drive_allowed`
(above), and a slow brain plans on frames a fast capture loop evicted
(the client now keeps 256 mappings and maps an evicted seq it once sent
on the newest frame; a seq it never sent still fails). Steps 2-8 below
remain to be run deliberately.

First, the brain must allow drive to a client it did not start itself: a
hand-started brain (`freefall serve` in a terminal) closes the session with
`invalid session.create or missing consent` unless the user config sets
`drive_allowed = true` (`~/.config/freefall/config.toml`; public #958). The
app's own launcher grants it by the owner handshake, with no config.

1. `--mode drive --act --text "open Notepad and type hello"` — text arrives
   once, in order (the KEYEVENTF_UNICODE pacing, public #1260). The
   confirmations of the brain's gate need one of: `--confirm-ask` (the
   terminal asks), `--confirm-yes` (all approved, the gate's plain refusals
   still stop the run), or nothing (every confirmation is denied and the
   run stops at the first one).
2. Hold Shift by hand while a line types: the batch must be refused and the
   modifier never enters the text.
3. Press Esc twice mid-type: typing stops within one character, and the
   results report the stop.
4. Move the mouse by hand during a driven click: the takeover must NACK the
   rest of the queue (poll_user between commands).
5. Start a drag (`down`, `move`, `up`), then Esc twice: the held button is
   released where the pointer is (`released:` line).
6. `--mode drive --private notepad` plus a command pointing at another
   app's window: refused off-target before anything is sent.
7. Run the client elevated and the target not (or the reverse): SendInput
   fails with the UIPI error, the batch reports it, nothing hangs.
8. Kill the client mid-batch from Task Manager: on the next start nothing
   is held down (the `Drop` release cannot run; keys are tracked per
   process, so a hard kill may leave keys down — note what happens).
