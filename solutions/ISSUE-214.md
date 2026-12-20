# Issue #214 — Background `type` can report ok while nothing was typed

- Upstream: https://github.com/walidboulanouar/freefall/issues/214
- Status: **needs platform**

## Verdict

Real macOS bug in the Background-mode client: the `type` step reports
`ok` with `via: "pid-events"` while the field never receives the text - the
per-process keyboard fallback returns success without verifying delivery.
The fix belongs in the macOS client's pid-events path (verify by reading the
field back or comparing the target's value before/after), which cannot be
built or exercised here (no Swift toolchain, no macOS).

## Response draft

Confirmed pattern: the pid-events fallback trusts SendInput/CGEvent
acknowledgement rather than the field's resulting value. Suggested fix: after
typing, re-read the focused element's value (accessibility API) and return a
verification error when it does not contain the typed text, so the planner
can retry instead of showing a green check. Can't verify on this OS - happy
to review a patch from a Mac contributor.
