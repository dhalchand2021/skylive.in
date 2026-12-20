# Issue #2404 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2404
- Status: **needs a platform**

## Verdict

On Windows 11 Background mode, `type "hello"` is planned correctly every
turn and the client reports `ok=true` (`disp` filled in the replay), but
the text never appears in Notepad and the run ends "the same actions kept
repeating without progress" (`app` column empty throughout). The model and
brain are fine; the last mile is.

The reporter's own reading matches how the Windows client works: in
Background mode keys are posted as window messages to the target's
windows, and Windows 11's Notepad may simply ignore them - but confirming
that, and deciding what to do about it (which apps accept posted keys,
whether a fallback input path is needed, and how it interacts with Drive
mode being refused on Windows today) requires a Windows 11 machine to
reproduce with a message log. Nothing in this environment can drive or
observe a real Windows input path.

Side notes from the same report, tracked separately: a thinking model
(Ollama qwen3-vl) burning its whole reply on reasoning and returning empty
text is a provider/decider clarity issue, and `freefall` not being on PATH
after the MSI install (only `freefall-brain` and `freefall-windows`) is a
docs/packaging follow-up.

## Response draft

Your reading is the right one to test: Background posts keys as window messages, and Windows 11 Notepad may not accept them - the replay shows the client doing its part while the app never sees the text. This needs a Windows 11 machine with a message-level log to confirm and to decide the fallback, so it is marked needs-a-platform; if you can run it under a tool that logs window messages (or tell us the Notepad window class you see), that pins it down. The thinking-model and PATH points are noted as separate follow-ups.
