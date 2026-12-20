# Issue #1508 — Mac Permission

- Upstream: https://github.com/walidboulanouar/freefall/issues/1508
- Status: **triage**

## Verdict

Support question: clicking 'Open' next to Accessibility routes to macOS's
'System & App Protection Override' and the user is worried about the
warning text. Guidance, not a defect - the dialog is macOS's standard TCC
prompt for input-monitoring/accessibility access.

## Response draft

That redirect is macOS's own privacy pane: Freefall needs Accessibility
(to move the pointer/keys) and the warning is Apple's standard text for
any app with that power. Freefall's actions stay behind the safety gate
(confirmations before sends/deletes) and dry-run is the default - you can
revoke any time in System Settings > Privacy & Security. If the button
lands on the wrong pane for you, your macOS version + a screenshot would
help us file an app-side fix.
