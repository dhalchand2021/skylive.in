# Issue #2082 — An instant scroll can report done on a pre-input frame when its metadata arrives late

- Upstream: https://github.com/walidboulanouar/freefall/issues/2082
- Status: **triage**

## Verdict

Confirmed with a precise split-message repro: the instant scroll check
can accept a frame captured BEFORE the scroll. Frame18's JPEG (client
timestamp 1.45, input at 1.5) is accepted when its `captured=1.4`
metadata arrives after the ring's META_GRACE_S window (150 ms > 50 ms),
because grace expiry accepts on pixels alone; metadata within the window
rejects correctly. The reporter offers to coordinate: start with the
provably early envelope, preserve equality on coarse clocks, keep the
legacy no-metadata wait bounded - plus the offline regression including
a legacy client.

## Response draft

Agreed on all three principles, and the envelope guard is the right
first move: a frame whose send envelope is at or before the command's
client time is provably pre-input, so `shows_after` should reject it
without waiting for `captured` at all (that alone fixes your 15 ms and
150 ms rows). For frames whose envelope is AFTER the input, the grace
window should prefer waiting for `captured` over accepting on pixels -
with the legacy no-envelope/no-metadata client keeping the bounded
grace it has today, so old clients are not stalled. Equality on coarse
clocks (`captured == at`) should keep whatever the current
`captured > client_t` comparison does today. Please take the PR with
your three cases plus the legacy-client control; the ring's shows()
and session's scroll check are the two functions to touch, and I would
not want to retime them blind.
