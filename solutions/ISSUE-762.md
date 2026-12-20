# Issue #762 — Have you considered making an iOS version for mobile phones?

- Upstream: https://github.com/walidboulanouar/freefall/issues/762
- Status: **triage**

## Verdict

Feature request: an iOS version. The repo ships a macOS menu-bar app plus
headless clients for Windows/Linux; an iOS client would need a whole new
capture/input stack (screen recording APIs, no background execution
freedom) and is far outside current scope.

## Response draft

iOS is a bigger bet than a port: no global event injection, screen
capture only in-app, and background execution limits change how the brain
could drive anything. Not on the roadmap; the Mac app plus the phone-pairing
idea on #165 are the closest existing directions.
