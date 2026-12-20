# Issue #2476 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2476
- Status: **fixed on this fork**

## Verdict

`StreamGuard.feed` treated an empty delta (`Delta("", offset=o)`) as real
text:

- Queued ahead of a gap: `Delta("", 5)` with nothing at 5 yet went into
  `_pending[5]`, so when the real chunk `world` arrived at 5 the stored `""`
  did not match and the stream reported divergence (and `missing`/`reordered`
  moved for a chunk that carries no information).
- Counted as a repeat: two empty deltas at the same offset incremented
  `repeats`, which the repeat guard then acted on.

Fixed in src/freefall/brain/stream_guard.py: after attempt handling and the
negative-offset check, an empty chunk returns `""` immediately - no pending
entry, no repeat, no missing count - so it cannot collide with the text that
really belongs at that offset. Non-empty chunk handling, restarts, bounds
and the repeat/reorder counters are untouched.

Tests in tests/test_stream_repeats.py: an empty delta between a word and
the text at its own offset passes through with `diverged is None`,
`repeats == 0`, `missing == 0`, and consecutive empty deltas never count as
repeats.

## Response draft

Fixed: StreamGuard now ignores empty deltas outright - they no longer queue
ahead of a gap (which later read as divergence against the real text at that
offset) or count as repeats. Covered by two tests in
test_stream_repeats.py; all other chunk handling is unchanged.
