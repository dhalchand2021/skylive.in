# Issue #1791 — write_wav truncates an existing recording when the PCM byte rate overflows

- Upstream: https://github.com/walidboulanouar/freefall/issues/1791
- Status: **fixed on this branch**

## Verdict

Confirmed: `write_wav` validated only `rate > 0`, then `wave.open(...,
"wb")` truncated the destination before `setframerate`/header write could
raise on an overflowing rate - an existing recording was eaten.

Fixed on this branch (commit `3ab72df`): the rate is range-checked against
the 32-bit WAV header field before the file is opened. Test:
`tests/test_audio_cli.py::test_write_wav_refuses_an_overflowing_rate_without_truncating`
(raises ValueError, destination keeps its old bytes).

## Response draft

Fixed: the sample rate is validated before the destination is touched,
so a bad rate is a ValueError and the previous recording survives. Your
repro is now the regression test. The same up-front-validation rule
probably belongs in the other wave-writing helpers if any appear later.
