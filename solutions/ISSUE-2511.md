# Issue #2511 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2511
- Status: **fixed on this fork**

## Verdict

The verify loop in `Bench.run_one` checked `time.monotonic() < deadline`
only before each iteration, but both `read_label` calls are awaits: a label
read that starts inside the window can finish after it, and `verified`/`ok`
were assigned from that late read - so an offline replay that slowed the
reads down could count a result first observed after the deadline as a
success (denominator unchanged, numerator inflated).

Fixed in src/freefall/bench_live.py: the loop moved into
`Bench._verify_window`, which re-checks the deadline after each
`read_label` before accepting `search_done`, and refuses a late
`opened-label` match outright (`break` with `r.ok` false), leaving the run
in the denominator. `GuardTripped`, the 50 ms cadence and in-window
behaviour are unchanged.

Tests in tests/test_bench_live.py: with a fake clock that expires during
the reads, a matching label leaves `ok`, `verified` and `search_done` all
unset; the same labels inside the window still set all three.

## Response draft

Fixed: the verification window now re-checks the deadline after each
`read_label`, so a label that arrives after the window leaves `r.ok` false
and the run counts in the denominator instead of being credited as a
success. In-window runs behave exactly as before; covered by a fake-clock
regression in test_bench_live.py.
