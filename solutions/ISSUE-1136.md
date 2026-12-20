# Issue #1136 — test(data_dir): fresh-home test sets HOME but Windows resolves home from USERPROFILE

- Upstream: https://github.com/walidboulanouar/freefall/issues/1136
- Status: **triage — contributor has the fix ready, waiting for their PR**

## Verdict

Correct diagnosis: `tests/test_data_dir.py`'s `home` fixture sets only
`HOME`, while `Path.home()` on Windows reads `USERPROFILE`, so the socket
path lands in the real profile; the test also hard-codes the POSIX
`control-8765.sock` name where Windows uses `control-8765.json`, and
`tests/conftest.py` currently skips the test on Windows.

The proposed fix (set `USERPROFILE` alongside `HOME`, expect the
platform's endpoint filename, drop the conftest skip) is complete and safe
— nothing in `src/` reads `USERPROFILE` directly, and POSIX `Path.home()`
prefers `HOME`, so behaviour there is unchanged.

The reporter states the fix and test run are ready and they will open the
PR shortly, per the claim-first convention (#165): leave it to that PR
rather than duplicating it. Same status family as #1063 (Bangla), #952
(Urdu), #1004 (Hindi), #1150 (pt-BR).
