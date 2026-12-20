# Issue #1017 — Continuous Mandarin input can split a single command before its negation

- Upstream: https://github.com/walidboulanouar/freefall/issues/1017
- Status: **triage**

## Verdict

Deep-cut voice pipeline report: a250 ms silence inserted near the comma in
"读出标题，不要点击。" splits the utterance so the negation lands in a later
chunk sent separately. Root cause is the VAD/chunking policy in continuous
input, not the planner. Reproducing needs the exact synthetic-PCM harness
the reporter used; the fix (hold the chunk open across short silences until
a clause boundary) is a design change to continuous-mode segmentation.

## Response draft

Excellent repro - the comma pause falling inside the silence gate is
exactly how a negation gets orphaned. Two candidate fixes: (a) extend the
hold time so a chunk only closes after a longer silence (or a terminal
punctuation guess), (b) never dispatch a chunk that ends on a comma/连接词.
(a) is the safer general fix. If you can share the PCM generator + the
chunk boundaries you observed, we can turn that into a regression test.
