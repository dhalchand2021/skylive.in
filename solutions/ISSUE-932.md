# Issue #932 — Explore ChatGPT plan sign-in for Live voice through Codex WebRTC v3

- Upstream: https://github.com/walidboulanouar/freefall/issues/932
- Status: **triage**

## Verdict

Feature request: Live voice sessions through the existing ChatGPT/Codex
sign-in (Codex WebRTC v3) instead of a separate OpenAI API key. Depends on
Codex's WebRTC surface and terms - investigation + design, needs macOS to
ship the app-side prompt.

## Response draft

Attractive (no second key for voice), but it hangs on what Codex WebRTC v3
exposes to third-party clients and under which terms. Suggest a spike issue:
can a signed-in session mint a short-lived realtime token? If yes, the app
prompt ('use your sign-in for voice?') is easy; if no, this stays
blocked-upstream.
