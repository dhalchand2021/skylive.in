# Issue #2301 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2301
- Status: **triage**

## Verdict

LineParser.feed splits planner output on "\n" only, so a carriage return
inside a line survives into cmd.raw, which is what the confirmation prompt
shows the user and what the risk decider is asked about - a \r can rewrite
the prompt text on screen. The gate already carries the right character set
(LINE_BREAKS, safety/gate.py:745).

Why it is triage and not a sweep fix: LineParser feeds the parity fixture
suite, and the standing rule from #2273/#2301 is that no grammar or
line-breaking change lands without regenerating the parity fixtures in the
dev repo with cargo, which this environment does not have. The change
itself would be one line - split on the same LINE_BREAKS set the gate
uses.

## Response draft

Triage: apply the LINE_BREAKS split in LineParser.feed together with a cargo-regenerated parity fixture (make parity-fixtures), or confirm the fixture set cannot contain \r and land it with that evidence.
