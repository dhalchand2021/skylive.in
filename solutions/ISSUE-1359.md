# Issue #1359 — Drive mode drops the app connection; Live mode talks but never acts (v0.2.0)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1359
- Status: **needs platform**

## Verdict

macOS v0.2.0 report with two bugs: switching to Drive drops the app's
brain connection, and Live talks but never acts (openai:gpt-6-luna planner,
Gemini Live). Both live in the Swift app + macOS client paths; needs that
OS and the reporter's brain.log/session history to diagnose.

## Response draft

Two separate reports would help here: (1) for the Drive disconnect, the
brain.log lines around the mode switch (and whether the client reconnects),
(2) for Live-never-acts, one Live session's event history from
history.json. Both are app-side and need a Mac to reproduce - if you can
attach those two artifacts, each becomes its own actionable issue.
