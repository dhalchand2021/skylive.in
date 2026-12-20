# Issue #1207 — Mic never starts: "Failed to create tap due to format mismatch" when the input device rate differs from the output (48 kHz in, 44.1 kHz out)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1207
- Status: **needs platform**

## Verdict

macOS audio bug: push-to-talk never starts - AVAE 'Format mismatch:
input hw 1 ch 48000 Hz vs client 44100 Hz' when the input device rate
differs from the output. The engine must convert (AVAudioConverter) instead
of assuming matching formats. Needs macOS + that hardware to reproduce and
verify.

## Response draft

Classic AVAudioEngine trap: the input node's format must be converted to
the engine's processing format (or vice versa) with an AVAudioConverter when
the hardware rates differ. Suggest installing the tap on the input node's
actual hardware format and converting once into the 44.1 kHz graph. Needs a
Mac contributor to verify on 48k-in/44.1k-out hardware like yours.
