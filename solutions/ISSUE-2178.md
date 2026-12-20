# ISSUE-2178: Windows typing action interrupted when it reaches the end of a text input

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2178
- **Status:** needs-platform
- **Dates:** reported 2026-12-17 (v0.3.0)

## Summary

On Windows, a `type` into a text field stops when the text reaches the
field's end — the remaining characters are lost instead of the input
scrolling or the type completing.

## Findings

On other platforms a full field keeps accepting text (the control scrolls
or wraps); a stop-at-end behaviour is characteristic of a length-limited
edit (ES_NUMBER/limit) or of an input path that treats a rejected
character as fatal and aborts the rest of the batch. The Windows type
path is `input/win.py`'s SendInput sequence, which sends blindly — so the
"stop" is more likely the *field* refusing and the client not continuing,
or a per-character failure the Rust sidecar reports as an interruption.

## Status: needs-platform

No Windows environment here to reproduce with a bounded input.

## Next

On Windows: type a long string into a `maxLength`-bounded edit and watch
`log --jsonl` — does the client report an error mid-string, or does it
report success while the field stopped? The answer separates "we stopped"
from "the field stopped and we did not notice".
