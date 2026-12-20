# Issue #1732 — macOS: a second request submitted while connecting disappears from the Ask field and never runs

- Upstream: https://github.com/walidboulanouar/freefall/issues/1732
- Status: **needs platform**

## Verdict

macOS: a second request typed while the app is connecting clears the Ask
field, then dies with 'Invalid event or busy session' once connected -
never enters History. The app should queue or restore the text instead of
consuming it. Swift app fix; needs macOS.

## Response draft

Losing typed text on a failed send is the worst outcome: the field should
either queue the request until the connection lands or restore it with an
error - never clear on send-before-connected. Straightforward app-side fix
with a test around the connecting state; needs a Mac contributor.
