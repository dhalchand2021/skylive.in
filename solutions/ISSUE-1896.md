# Issue #1896 — Written routines: save a plain-English request and run it by name

- Upstream: https://github.com/walidboulanouar/freefall/issues/1896
- Status: **triage**

## Verdict

Feature design: written routines - one small text file per routine
(name, app, mode, instructions), `review` mode that only points (Guide
rules) vs `act` mode with the normal gate, `{client}` blanks, a
`freefall routines` subcommand family, recorded routines winning name
collisions. A coherent design that builds on #138/#539 and the existing
routines match in Session.start.

## Response draft

This is a well-specified design and it slots into what exists:
`Session.start` already resolves `routines.match`, so written routines
can be another source beside recorded ones, with recorded winning the
name as you say. Two suggestions for the first PR: keep `review` mapped
onto the existing Guide mode rather than a new mode (the gate, confirmations
and 'point, never click' rules come for free), and store files under the
data folder's `routines/` with the same JSON shape as the export format so
import/export is free. Happy to review a slice that does list/show/add/run
first.
