# Issue #2048 — Return after `type` always asks for confirmation, even in Chrome's address bar

- Upstream: https://github.com/walidboulanouar/freefall/issues/2048
- Status: **triage**

## Verdict

Confirmed with a deterministic offline test (4 cases: return-alone and
type|return across replies pass; type+return and cmd+l|type+return in one
reply ask with 'the focused element is unknown' even though the client
reports the omnibox after every line). Root cause as analysed here:
`_client_stale` (a focus-moving line planned this turn excludes the
client report at plan time) plus `FOCUS_REPORT_LAG_S = 1.2` rejecting a
report that arrives soon after the move - identity (after_cmd == the last
line sent, the same rule front_bundle already uses) is stronger than
timing, but the fix has to re-read focus at dispatch, not only at the
preflight plan. A fix attempt on this branch was reverted for touching
the safety gate's trust rules blind; the reporter offered to take the
PR with their harness. The separate 'multiline type presses Return'
rule is a design question on top.

## Response draft

Your reproduction is the right one and the analysis matches what the
code does: `_client_stale` plus the settle lag make a same-reply
`type` + `press return` ask no matter how promptly the client reports.
The shape of the fix I would review: (1) a report whose after_cmd equals
the last line sent bypasses the FOCUS_REPORT_LAG_S filter (identity >
timing - front_bundle already trusts exactly that report), (2) before
gating a plain key/text line with unknown focus, wait a bounded moment
(~300 ms) for that report instead of asking immediately, and (3) make
`_client_stale` yield to a report that post-dates the focus-moving line.
I did not land it here because every one of those touches the safety
gate's trust rules and I cannot exercise macOS focus flows - please take
it with your harness; the four-case test in your issue is the acceptance
test, and I would keep the multiline-Return rule as a separate
discussion.
