# Issue #1994 — italian

- Upstream: https://github.com/walidboulanouar/freefall/issues/1994
- Status: **triage**

## Verdict

One-line request to add Italian (UI strings and/or Italian speech
recognition). Localized UI is not implemented yet (English-only), so
this joins the i18n roadmap.

## Response draft

Italian is on the list - the practical order is: (1) STT language
support, which the hosted providers already give (Whisper and Parakeet
accept `--language it`, Parakeet's v3 lists Italian) so speech input can
work today with a flag, and (2) UI strings, which needs the app's copy
extracted into a strings table first. If you want to start, the smallest
useful PR is an `--language` pass-through for STT with Italian in the
tested set.
