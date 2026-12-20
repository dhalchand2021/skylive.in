# Issue #2333 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2333
- Status: **fixed on this fork**

## Verdict

EnergyVAD.feed decided voice/silence on the whole PCM frame: a chunk
containing a 60 ms tone plus silence had a level above threshold and was
counted in full, so the same PCM opened a start_ms=90 utterance with one
chunk size and not another (reporter measured 20 ms feeds never starting
and 30 ms feeds starting at 390 ms).

Fixed: the two counters (_voiced_samples for start, _silent_samples for
the hangover) now count 10 ms sub-frames against the same threshold, while
events, pre-roll and the noise-floor adaptation stay frame-level, so
utterance contents are unchanged. Tests in tests/test_vad_chunk_boundary.py:
a 60 ms tone never starts at any chunk size (10/20/30/40 ms), a 120 ms
tone starts at every chunk size, and a word split across 4096-byte frames
still arrives whole in the end event. The existing noise-escape and
empty-frame suites stay green.

## Response draft

Fixed on this fork - start and hangover timing no longer depend on how the microphone chunks the stream.
