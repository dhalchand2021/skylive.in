# Issue #210 — macOS: regression coverage for reply bubble crash after text submission

- Upstream: https://github.com/walidboulanouar/freefall/issues/210
- Status: **triage**

## Verdict

Request for regression coverage of an old SwiftUI crash (0.2.0, `c1bfb38`):
`SpeechBubble.body` - 'Can't take a prefix of negative length'. The crash is
in the reply-bubble drawing path of the Mac app; covering it needs a SwiftUI
test host on macOS, which this environment cannot run. The reporter supplies
the crash signature and a plausible timeline trigger (submit while drawing).

## Response draft

Thanks for the precise crash signature. A regression test needs a SwiftUI
host on macOS, so this is a good task for a Mac contributor: render the
bubble with a prefix length of 0 mid-animation and assert no trap. If the
bubble code has changed since 0.2.0, the first step is confirming the crash
still reproduces on main.
