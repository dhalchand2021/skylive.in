# Issue #2321 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2321
- Status: **fixed on this fork**

## Verdict

keep_unnamed_local (safety/egress.py:98) exists to keep an unnamed hosted
speech-to-text from sending the voice anywhere, but it hard-set
cfg.stt = "off", so on a machine with parakeet:v3 already downloaded push
to talk silently stopped working even though a perfectly good local voice
was sitting there.

Fixed: the function now asks local_speech.downloaded() first and, when a
local voice is ready, configures it (note: "push to talk uses parakeet:v3
on this computer instead of ...") instead of switching voice off; only when
nothing is downloaded does it fall back to off with the existing hint. The
--only-named-hosted disclosure test still passes unchanged in a fresh
environment (no model -> off + the original note). Test:
test_a_downloaded_voice_keeps_push_to_talk_working.

## Response draft

Fixed on this fork - serve --only-named-hosted now keeps push to talk working with a voice that is already on the machine.
