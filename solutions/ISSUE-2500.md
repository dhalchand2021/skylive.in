# Issue #2500 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2500
- Status: **triage**

## Verdict

A VoiceOver/screen-reader user asks for Freefall to work well with
VoiceOver and lists concrete improvements. This is an accessibility feature
request, not a defect in current behaviour: Freefall is a visual automation
agent (it looks at the screen and acts), and its own UI surface (the
companion, task history, settings) is where VoiceOver support would apply.

No code exists for this on either side; it needs a maintainer decision on
scope (which surfaces must be VoiceOver-accessible, and whether the agent's
own output should be readable) before implementation. Nothing on this
branch can be verified against VoiceOver without a Mac.

## Response draft

Triaged as a feature request: VoiceOver support needs a scope decision from
the maintainer - which of Freefall's own surfaces (companion, history,
settings) must be accessible, and whether the agent's replies should be
announced. No code exists yet; a macOS + VoiceOver environment would be
required to verify any of it.
