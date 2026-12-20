# Issue #1573 — Direct commands (`act` / MCP `freefall_act`) press Send and Confirm without asking when the decider is `local`

- Upstream: https://github.com/walidboulanouar/freefall/issues/1573
- Status: **triage**

## Verdict

Safety-design inconsistency: direct `act` / MCP `freefall_act` pressed
Send and then Confirm in FixtureApp with the offline `local` decider and
`--confirm no`, while the same instruction as `run_task` asked first. The
act path runs the lines through the session's gate with the client's
confirmation setting (`session.confirmations`, turned off by `--confirm
no`), while the task path asks via the planner gate. Which behaviour is
authoritative when the client explicitly passed `--confirm no` is a
maintainer ruling, not a mechanical fix.

## Response draft

The inconsistency is real: `act` honours the session's `--confirm no`
while `run_task` asks anyway. The ruling needed: does an explicit
`--confirm no` on the socket mean 'I accept raw act lines unattended' (then
run_task should follow it), or should mutating clicks like Send/Confirm
always confirm regardless of the flag (then act should ignore it for
mutating steps)? Either way there should be one code path and a test pinning
it - the current split is the actual bug.
