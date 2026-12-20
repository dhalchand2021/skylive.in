# Issue #1156 — macOS keeps showing Listening when microphone audio stops arriving

- Upstream: https://github.com/walidboulanouar/freefall/issues/1156
- Status: **triage**

## Verdict

Claimed-by-reporter macOS fix: the menu-bar 'Listening' indicator stays on
when microphone audio stops arriving (tested with stubbed engine start/stop
on df37774). The reporter asks whether work is in progress and offers the
patch; needs macOS to verify, so this environment can only track it.

## Response draft

No known work in progress on this - please go ahead with the patch. Your
approach (drive the indicator from actual audio frames, not just engine
state) matches how the other indicators work; include a test with the
generated-buffer feed you described, and a Mac reviewer can verify the
visual half.
