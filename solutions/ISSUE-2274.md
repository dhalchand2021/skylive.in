# Issue #2274 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2274
- Status: **needs a platform**

## Verdict

Swift client bug: ClientSession.answerAX
(app/Sources/FreefallClient/ClientSession.swift:648) documents that a
session with a target app answers about that target only and that the
query's own app is ignored, but the next line uses q.app whenever it is
present, so ax.query honours the brain's app in a session without a target
- exactly what comment and schema forbid.

The fix is a Swift change in the macOS client; this sweep builds and tests
the Python brain only.

## Response draft

Needs the macOS client toolchain - the patch is one line at ClientSession.swift:648 (drop the q.app fallback when config.targetApp is nil, per the comment), plus a client test.
