# Issue #2101 — macOS: Let users change the push-to-talk shortcut from Voice settings

- Upstream: https://github.com/walidboulanouar/freefall/issues/2101
- Status: **triage**

## Verdict

Request: a talk-shortcut recorder in Settings -> Voice -> Listening so
users do not have to jump to Shortcuts; both panes should show the same
binding with the same conflict checks, surviving relaunch. The body notes
#2096's Voice settings change already addresses this.

## Response draft

Agreed on the need, and per your own note #2096 owns the Voice-pane
change - this issue is best closed as covered by #2096 (or kept as its
acceptance checklist: same binding in both panes, shared conflict check,
live update, persistence). The one thing to keep visible is the conflict
path from #1774 (input-source clash fallback) so the recorder shows the
same resolution the app ends up using.
