# Issue #2350 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2350
- Status: **needs a platform**

## Verdict

macOS UX bug: after Esc twice the pill shows "Stopped" and every later
command - including MCP commands - is refused; nothing on screen says how
to resume (ClientSession.userInput .killAll sets stopped = true).

## Response draft

Needs the macOS client toolchain - the fix is in the Swift client (surface a resume affordance and/or let an explicit MCP request clear stopped), not the Python brain.
