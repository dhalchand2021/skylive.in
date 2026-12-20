# Issue #1079 — You can’t open the application “Freefall” because it is not responding.

- Upstream: https://github.com/walidboulanouar/freefall/issues/1079
- Status: **triage**

## Verdict

Support report, one line + no environment: 'You can't open the
application Freefall because it is not responding' (macOS launch failure).
Likely Gatekeeper/TCC or a first-launch hang, but nothing diagnosable is
attached.

## Response draft

That dialog means macOS killed the app during launch. Quickest split:
run `xattr -l /Applications/Freefall.app` (quarantine flag) and launch from
a terminal (`open -a Freefall` after `/Applications/Freefall.app/Contents/MacOS/Freefall`)
to capture the actual error. Send that output plus your macOS version.
