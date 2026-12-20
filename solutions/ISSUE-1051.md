# Issue #1051 — macOS: planner loops on open "App" + shortcut when target window is occluded (Background) or on a secondary display (Drive)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1051
- Status: **triage**

## Verdict

macOS multi-display planner loop: 'open App' + shortcut repeats when the
target window is occluded (Background) or on a secondary display (Drive).
Needs that dual-display macOS setup to reproduce; the loop-guard fixes
elsewhere (#955-era) don't cover the display/occlusion case. Out of scope
for this environment (no macOS).

## Response draft

The planner seeing 'still not frontmost' forever is the classic loop when
the activation path can't work (occluded window / display the activation
API ignores). A concrete next step: a log line showing the three attempts
and what `NSWorkspace` reported each time - that tells us whether to add a
loop guard for 'activation didn't change the frontmost app' or fix the
activation call. Needs a Mac contributor to verify.
