# Issue #845 — macOS onboarding can get stuck on Checking after editing an API key and report a failed save as successful

- Upstream: https://github.com/walidboulanouar/freefall/issues/845
- Status: **needs platform**

## Verdict

macOS onboarding bug: 'Check and save' shows a stale status - the button
stays disabled on the old check's result after the key was edited
mid-flight, and a failed save can be reported as successful. Race in the
Swift form's response handling (response must be discarded when the field
changed); needs macOS to build and test.

## Response draft

Classic stale-response race: the check that returns must be ignored when
the field no longer matches what it checked (compare a generation counter
or the submitted key against the current field). A failed save must map to
an error state, never success. Needs a Mac contributor to land it with a
test around the delayed-stub flow you described.
