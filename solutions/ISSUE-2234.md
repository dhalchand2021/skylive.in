# Issue #2234 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2234
- Status: **triage**

## Verdict

Feature request: an option that makes Background mode bring recognised
terminal apps to the front and refuse input unless the terminal is
frontmost with an on-screen window, as a guard against shell-bound
mistakes. The reporter links a community commit sketch and suggests a
preselected list of popular terminals plus a user-chosen set.

This changes the Background consent model (which apps may receive input),
so it belongs to a maintainer decision, not a sweep fix.

## Response draft

Feature request - the linked commit is a starting point; needs a design decision on defaults and how refusal is surfaced.
