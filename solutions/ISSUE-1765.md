# Issue #1765 — Typing a Windows path turns `\n` and `\t` into Return and Tab

- Upstream: https://github.com/walidboulanouar/freefall/issues/1765
- Status: **triage**

## Verdict

The parser's escapes are documented JSON semantics (`\n`, `\t`, `\\` are
deliberate: they let `type` put a tab or newline into a text area), and
`_unquote` implements exactly that - so `C:\temp` becoming `C:<TAB>emp` is
the documented reading of `\t`, not a regression. Windows paths are simply
the case where an escape sequence and a path collide.

The guidance is the fix: type Windows paths with forward slashes
(`C:/Users/<you>/notes.txt` - Windows APIs accept them everywhere Freefall
types) or double the backslashes (`C:\\temp`). No code change without
changing the documented escape contract that macOS dictation and textarea
input rely on.

## Response draft

Thanks for the careful report. The `\n`/`\t`/`\\` handling is the
documented JSON-style escape contract `type` has always had - it is how a
tab or newline reaches a multi-line field at all. For Windows paths the
two safe spellings are forward slashes (`C:/Users/<you>/notes.txt`) or
doubled backslashes; a single-backslash path is ambiguous by design
(`C:\\temp` is a path, `\\t` is a tab). If you'd like, we can improve
the error text: a `type` argument containing a lone `\\t`/`\\n` inside a
`C:` path could get a one-line hint suggesting forward slashes.
