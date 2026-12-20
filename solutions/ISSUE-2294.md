# Issue #2294 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2294
- Status: **triage**

## Verdict

Field report: 5/5 Background tasks failed on macOS 27.2.1 with
anthropic:claude-haiku-5-5 - Calculator and TextEdit tasks included -
while install, checksum and onboarding were fine. The report reads as a
planner/provider behaviour issue (tasks start, nothing finishes) but
carries no brain log or task transcript.

## Response draft

Triage: needs the brain log for one failing task (the task_start/plan/done lines) to see whether the planner refused, the gate denied, or the app never received the commands.
