# Issue #1949 — Proposal: centralize frame freshness and capture-hold state

- Upstream: https://github.com/walidboulanouar/freefall/issues/1949
- Status: **triage**

## Verdict

Design proposal (feedback requested before an implementation PR):
extract the frame freshness/hold invariant - hold generation,
post-clear metadata, frame_hold, fresh-frame waiting, allow_held and
fresh_after - into one internal FrameReadiness module, Python-first
(Session -> FrameReadiness -> Brain/WireSink), no protocol or Swift
changes, keeping the final transport-side check and the existing tests.

## Response draft

The boundary you propose is the right one: the invariant is currently
stated in five places (Session.note_frames_held, Session.frame_hold,
Session.fresh, Brain._wait_frames, WireSink.execute) and a single owner
with the existing tests moved alongside would make the rule auditable.
Yes to Python-first - the Swift client's copy can adopt the same names
later without protocol change. Two constraints to keep in the first PR:
the final pre-send check must stay in WireSink (defence in depth, not
moved behind a helper), and the generation counter must remain opaque to
the wire (ints only). Go ahead with the slice; the acceptance list you
wrote is the review checklist.
