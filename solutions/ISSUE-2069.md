# Issue #2069 — Windows: the UIA readback reports type_not_delivered after the text has arrived

- Upstream: https://github.com/walidboulanouar/freefall/issues/2069
- Status: **needs platform**

## Verdict

Windows Server 2025 runner: reproduces #1966 (type reaches nothing),
then confirms the #1215 child-control + UIA readback fix makes text
arrive in Notepad - but the readback verification reports
`type_not_delivered` with `Notepad holds: []` while the screen clearly
shows the text (recording linked). The #1215 `FREEFALL_WINDOWS_E2E=1`
gate would therefore fail a type that worked: a false negative that would
turn a working fix red.

## Response draft

Valuable on two fronts: it confirms the #1966 direction (text arrives
with child-control targeting) and shows the readback gate cannot yet see
Notepad's text - likely reading the wrong UIA element (the window's
ValuePattern vs the edit control's TextPattern, or a stale control
reference after the child attach). The gate should be loosened to 'text
present anywhere under the target window' before #1215 lands, or it will
block the fix it is meant to protect. We cannot build or run Windows here,
so this needs a Windows contributor - your recording is the evidence
that the delivery half already works.
