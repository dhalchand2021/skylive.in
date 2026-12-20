# Issue #831 — macOS (Apple M5, 26.6.2): menu-bar popover opens in drifting position, permissions re-prompted after granting, commands never execute

- Upstream: https://github.com/walidboulanouar/freefall/issues/831
- Status: **needs platform**

## Verdict

macOS 26.6.2 / M5 support report with three symptoms: popover position
drifts between opens, permissions re-prompted after granting, commands
never execute. All three live in the Swift app (window positioning,
TCC permission state, execution pipeline) and need a real Mac with those
builds to diagnose; no logs or crash reports are attached.

## Response draft

Three separate symptoms, all app-side: (1) popover anchoring, (2) TCC
re-prompts usually mean the bundled binary's code signature changed between
builds (re-grant once from a rebuilt app), (3) 'never executes' needs the
brain-window log around a failed command. If you can rebuild from source
(`make app`) and retry, that splits signature issues from logic issues -
and a log from a stuck command would let us take it from there.
