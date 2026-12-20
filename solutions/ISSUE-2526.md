# Issue #2526 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2526
- Status: **needs platform**

## Verdict

macOS 27.0, Apple Silicon, ChatGPT-plan provider: the step shows
`Clicked` (`ok: true`) but the click never reaches Chrome's web content -
first in Background mode, then in Drive mode after a `box`. Two related
paths where the "clicked" acknowledgement does not mean the page received
the event (Background mode's click delivery into Chrome web content, and
the post-`box` path in Drive mode).

Reproducing needs a Mac with the packaged app, Chrome on YouTube, and
Background/Drive mode - none of which this branch can run; the offline
suite and the Windows-less toolchain are the verification floor here. The
reporter's steps are precise enough to start, but any fix needs a Mac to
confirm the click actually lands.

## Response draft

Needs a platform: reproducing this needs the Mac app with Chrome in
Background mode (and Drive mode after `box`), which we cannot run from this
branch. The steps are clear - if you can capture `brain.log` from one
failing click we can match it against the click-delivery path and prepare a
fix for someone on a Mac to verify.
