# Issue #264 — Push-to-talk reports “invalid event or busy session”

- Upstream: https://github.com/walidboulanouar/freefall/issues/264
- Status: **triage**

## Verdict

Support report: Control-Space reports 'invalid event or busy session' and no
voice task is observed, even after clearing the conflicting macOS
input-source shortcut. The symptom points at the app's global-shortcut
registration (macOS event-tap path), which needs a live Mac to diagnose -
no reproduction steps or logs beyond the screenshot-level description are
included.

## Response draft

That error means the shortcut event never reached Freefall's handler (or a
session was still open). Check System Settings > Keyboard > Shortcuts >
Input Sources for a Control-Space conflict (you already did one pass - also
check App Shortcuts), then restart Freefall and watch the menu-bar icon for
'Listening'. If it still fails, a console log from the moment you press
Control-Space would tell us which registration step refused.
