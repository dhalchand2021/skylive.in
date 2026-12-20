# Issue #544 — App not running smoothly on mac

- Upstream: https://github.com/walidboulanouar/freefall/issues/544
- Status: **triage**

## Verdict

Support report with a screenshot only: nothing records, 'unable to
transcribe or start the task', tried other models including local Ollama.
No OS/version/log details. The transcription failure path usually means the
microphone permission was denied or the STT provider has no key - both need
information this report doesn't contain.

## Response draft

The 'unable to transcribe' line usually means the mic never reached us:
check System Settings > Privacy & Security > Microphone for Freefall, then
retry. If it persists, send the brain-window log lines around the failure
plus your OS version and provider/model - that will show whether STT is
rejecting the audio or the provider call is failing.
