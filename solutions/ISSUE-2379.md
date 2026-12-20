# Issue #2379 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2379
- Status: **needs a platform**

## Verdict

On macOS 27 every `session.create` reports `input_backend: "none"` and
`modes: ["dry-run"]`; Input Monitoring, Accessibility and Screen Recording
are all granted and AX works, so the gate message ("Drive requires Input
Monitoring") is wrong. The reporter's disassembly is the root cause: the
app's `CGEventPoster.canPost` is a wrapper around
`CGPreflightPostEventAccess()` and the binary never imports
`CGRequestPostEventAccess`, and on current macOS post-event access must be
requested explicitly - an app that only preflights can never obtain it.

The fix is to call `CGRequestPostEventAccess()` when the user enables
"Allow Drive mode" and to correct the gate message, but the macOS app
(FreefallClient, Swift) is not in this repository - `clients/` holds
brain, core, linux, windows and protocol only - and building, signing and
verifying TCC prompts needs a macOS 27 machine. The CLI's QuartzBackend
path needs the same permission on the same machine, so a fix would have to
be checked end to end there.

## Response draft

Confirmed root cause: the app only preflights post-event access and never calls CGRequestPostEventAccess, so on macOS 27 canPost can never become true and Drive stays gated. The fix belongs in the macOS app, which is not in this repo, and needs a macOS 27 machine to sign and verify the TCC prompt - happy to guide the change (request on enabling Allow Drive mode, and fix the misleading Input Monitoring message) if the app repo can be opened up.
