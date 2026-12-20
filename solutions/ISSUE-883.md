# Issue #883 — Apple not able to verify

- Upstream: https://github.com/walidboulanouar/freefall/issues/883
- Status: **triage**

## Verdict

Support report with a screenshot only ('Apple not able to verify') - the
classic Gatekeeper path for an unsigned/unnotarized download. No
environment or build details; the fix is publishing signed+notarized
builds (already on the roadmap) or instructing users to right-click >
Open.

## Response draft

That's Gatekeeper refusing an unnotarized build. Short term: right-click
the app > Open (or System Settings > Privacy & Security > Open Anyway).
Long term the signed-and-notarized downloads on the roadmap remove this
entirely - the screenshot alone doesn't tell us which build you have, so
if it persists on the latest release, send the version line from
About Freefall.
