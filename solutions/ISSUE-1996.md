# Issue #1996 — macOS: resolve Swift compiler warnings in Draw.swift, DrawLayer.swift, BuddyModel.swift, and FixtureApp

- Upstream: https://github.com/walidboulanouar/freefall/issues/1996
- Status: **partially fixed**

## Verdict

Four Swift compiler warnings on main: Draw.swift's `where n == 4`
binding only to the last pattern, DrawLayer's deprecated onChange(of:),
BuddyModel's non-Sendable self capture in a @Sendable closure, and
FixtureApp's deprecated NSAppearance.current.

Fixed on this branch (commit `480e993`): three of four - the where clause
is repeated on each pattern, onChange uses the macOS 14 two-parameter
form, and FixtureApp draws inside
`performAsCurrentDrawingAppearance`. The BuddyModel Sendable capture is
untouched: weak-self, @unchecked Sendable and a MainActor annotation are
different safety contracts and need a reviewer's choice, not a blind
edit.

## Response draft

Three of the four are fixed and should be warning-free on the next
macOS CI run. For BuddyModel.flyAndLand the honest options are: annotate
the class @MainActor (best long term, but ripples through every call
site), an `@unchecked Sendable` conformance (pragmatic, main-thread
contract documented), or weak-self with a resume-on-nil guard (silences
only if optionals stop warning, and changes lifetime). I did not want to
pick a concurrency contract for you - if you state a preference, the
change is three lines.
