# Issue #2106 — 可以加入中文简体的汉化吗,完全看不懂界面上的意思

- Upstream: https://github.com/walidboulanouar/freefall/issues/2106
- Status: **triage**

## Verdict

Request (in Simplified Chinese): localize the UI into Chinese -
'without AI, multilingual became a non-essential skill' - the interface
is unreadable to Chinese-only users.

## Response draft

Same track as Italian (#1994): first the STT language pass-through
(hosted Whisper/Parakeet already accept Chinese), then the UI strings
need extracting into a strings table before any translation can land.
Contributions of a zh-Hans strings file would be welcome once the table
exists - the extraction PR is the blocker, and it is mechanical. If you
want to start with speech input in Chinese, `--language zh` through the
hosted STT works today.
