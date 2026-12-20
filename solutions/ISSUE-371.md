# Issue #371 — Drive mode stops itself when Karabiner-Elements is running and the task switches apps

- Upstream: https://github.com/walidboulanouar/freefall/issues/371
- Status: **needs platform**

## Verdict

macOS-specific: with Karabiner-Elements running, a Drive-mode task that
switches apps stops itself as `stopped` with no notes - Karabiner's event
tap makes the takeover detector read synthetic events as user input. The
takeover logic lives in the macOS client (event monitoring); diagnosing and
fixing (e.g. ignoring events flagged as injected/CGEventSource) needs a Mac
with Karabiner to reproduce.

## Response draft

Karabiner's event tap replays events that look like user input, so the
takeover detector stops the run. The usual fix on macOS is to ignore events
whose CGEventSource state says they are synthesized (or to filter events
originating from Karabiner's PID). Needs someone with Karabiner installed to
reproduce and verify - this environment can't run macOS.
