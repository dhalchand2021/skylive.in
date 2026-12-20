# Issue #1642 — macOS: No speech heard even if microphone is connected.

- Upstream: https://github.com/walidboulanouar/freefall/issues/1642
- Status: **needs platform**

## Verdict

macOS: push-to-talk says 'No speech heard' with a Rode NTG3 on a Focusrite
Clarett+ at 24-bit/96 kHz despite healthy input levels - the engine
format-mismatch family (#1207): tap format vs graph rate. Needs macOS +
that interface to verify a converter fix.

## Response draft

Levels in Focusrite Control but 'No speech heard' points at the engine
rejecting or misreading the device format (24-bit/96k in, 44.1k graph) -
same family as #1207. Workaround to confirm: set the Clarett to 48 kHz/16-bit
in Focusrite Control and retry. The real fix is converting the tap format
into the processing graph; needs a Mac contributor to verify.
