# Issue #1503 — Lines after a rejected line in the same reply still run

- Upstream: https://github.com/walidboulanouar/freefall/issues/1503
- Status: **triage**

## Verdict

Design issue: lines after a Rejected line in the same reply still run -
`type #7 ...` rejected, then `press return` submits whatever is in the
field. The loop deliberately logs the rejection, feeds it back and
continues (the model can correct within the reply); the reporter argues the
following lines assumed success. Safety-relevant behaviour change that
needs a maintainer ruling: stop the rest of the reply after a Rejected
line, or keep going with feedback?

## Response draft

The trade-off is real: stopping after a Rejected line is the safer
default (later lines were written against a world where the first one
worked - your `press return` example is exactly the dangerous shape), while
continuing lets a model recover inside one reply. My vote: stop the
remainder of the reply on Rejected, feed back the reason, and let the next
turn retry - same pattern already used for the truncated-line case
(#1483). Needs the maintainer's call and an offline test.
