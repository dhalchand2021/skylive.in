# Issue #2033 — After a scroll, early completion can discard a fully parsed answer or question

- Upstream: https://github.com/walidboulanouar/freefall/issues/2033
- Status: **triage**

## Verdict

Ordering bug with a clear scope question: a complete second reply that
holds only a written answer + done (or a clarification) can be reported
`completed` while the answer is never delivered to the client - the
high-score path cancels the held turn. The reporter asks whether a fully
parsed answer/clarification-only reply should be delivered BEFORE
completion is reported (a second action or mixed reply stays blocked;
Stop stays authoritative), and offers the offline regression for the
agreed behaviour.

## Response draft

Yes to the proposed scope: a reply that consists only of a written
answer (or a clarification) and done has nothing to act on - delivering
it before reporting completion cannot race an action, and 'the user asked
a question and got nothing' is strictly worse than a few milliseconds of
ordering. Mixed replies keep blocking (an action after an answer may
depend on the answer not being shown yet... rather: the action must run
first, so the current block stays), and Stop stays authoritative. Your
threshold table (0.79 vs 0.80/1.00) plus the say-only control is exactly
the regression to land - please take the PR with those three cases; the
cancellation path (high-score) is where the answer currently dies, so
that is the function to reorder.
