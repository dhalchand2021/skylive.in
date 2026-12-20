# ISSUE-2180: Turkish language support?

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2180
- **Status:** question
- **Dates:** posted 2026-12-17 (v0.3.0)

## Answer

Freefall has no per-language pack: what a model produces (plans, text,
keys) follows whatever language you and the model speak in. Two places do
care about Turkish specifically:

1. **Voice** — speech recognition and TTS use platform voices; Turkish
   works if the OS voice pack (macOS/Windows Settings → Language) is
   installed. Freefall does not ship recognizers.
2. **Input method** — typing Turkish characters (ğ, ş, ı, İ, ö, ü, ç)
   goes through the keyboard layout the OS has active; `type` sends the
   characters themselves, so with a Turkish layout (or a layout that can
   produce them) they land. Dead keys on some layouts can surprise this —
   if a character misbehaves, that is a concrete bug worth filing.

## For the reporter

Try a Turkish voice pack + Turkish layout and report anything that still
comes out wrong — with `log --jsonl` it is actionable.
