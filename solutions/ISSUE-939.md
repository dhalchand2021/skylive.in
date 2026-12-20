# Issue #939 — Windows Drive `type`: one-batch `KEYEVENTF_UNICODE` `SendInput` corrupts text in Win11 Notepad while returning `ok=true`

- Upstream: https://github.com/walidboulanouar/freefall/issues/939
- Status: **needs platform**

## Verdict

Windows client bug (Rust): one-batch `KEYEVENTF_UNICODE` SendInput drops or
repeats characters in Store Notepad while reporting `ok=true`; the same
stream is exact in a classic Win32 EDIT control. Rate/batching issue in the
Windows input path; needs cargo + Windows 11 + that Notepad to verify a
fix (e.g. chunked input with short delays and post-type verification).

## Response draft

Two actionable threads: chunk the unicode batch (SendInput can coalesce
under load) and, like #214, verify the field's value after typing instead of
trusting `ok=true`. Store Notepad's EDIT successor is stricter than the old
control, so a post-type read-back would catch this class generally. Needs a
Windows contributor with cargo to land and test it.
