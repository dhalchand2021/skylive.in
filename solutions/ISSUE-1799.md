# Issue #1799 — Gemini Live Interactions backend ignores interaction.requires_reconnection and leaves step.start tool arguments unparsed

- Upstream: https://github.com/walidboulanouar/freefall/issues/1799
- Status: **triage**

## Verdict

Two Gemini Interactions protocol gaps: `interaction.requires_reconnection`
is documented but ignored (reconnect only happens on ConnectionClosed),
and `step.start` tool arguments stay unparsed. Backend protocol work with
the reporter's event traces; needs a Live session or their stub harness to
verify.

## Response draft

Both match the documented protocol, so the code is behind its own
docstring. For (1), handle `requires_reconnection` in `events()` by
reconnecting with `interaction.connect {id}` before the next step - not
only in the ConnectionClosed path. For (2), parse the step.start arguments
where the other tool payloads are parsed. Your stub-session traces are the
right tests; happy to review a PR with them.
