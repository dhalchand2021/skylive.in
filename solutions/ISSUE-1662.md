# Issue #1662 — macOS: Drive clicks in scoped Chrome fail with "command failed or denied"

- Upstream: https://github.com/walidboulanouar/freefall/issues/1662
- Status: **needs platform**

## Verdict

macOS Drive: scoped Chrome clicks fail with 'command failed or denied'
even for blank README areas - scoped-app coordinate/action path in the
macOS client. Needs the app's history.json lines and a Mac to reproduce.

## Response draft

'Command failed or denied' on in-scope clicks suggests the scoped action
path is refusing before dispatch (focus or coordinate check). The
history.json entries for two failed clicks plus your exact Chrome window
layout would tell us which check fires - please attach those and a Mac
contributor can take it.
