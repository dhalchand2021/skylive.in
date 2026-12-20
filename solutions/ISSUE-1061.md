# Issue #1061 — Windows MSI launcher (freefall.cmd): trailing backslashes corrupt --text and quote-only or blank inputs fail

- Upstream: https://github.com/walidboulanouar/freefall/issues/1061
- Status: **fixed on this branch**

## Verdict

Reproduced by inspection of `clients/windows/packaging/freefall.cmd`: the ask
loop dropped every quote and passed the raw text through cmd's own argument
quoting, so (a) a trailing backslash swallowed the closing quote under
CommandLineToArgvW - `open C:\` and `open "C:\Temp\"` arrived corrupted,
which is exactly what `std::env::args()` parses on Windows - and (b) blank or
quote-only input reached the client as an empty `--text`, which `parse_args`
rejects with '--text needs a non-empty request'. `set /p` also stops at 1023
characters (splitting longer lines into phantom tasks, #1292).

Fixed on this branch (commits `672e8f4`, superseded by the Python bridge in
this batch):

- The `:ask` loop now reads the console line with the **bundled Python**
  (`brain\python\python.exe -I -B -c ...`): `sys.stdin.readline()` takes any
  length and full Unicode off the console (no cmd quoting layer at all), and
  the client's argv is built by `subprocess.run([client, '--text', task])` -
  Python's `list2cmdline`, which implements CommandLineToArgvW correctly,
  including trailing backslashes and embedded quotes.
- Blank, whitespace-only and quote-only lines exit 2; the launcher's
  `if errorlevel 2 if not errorlevel 3 goto ask` re-asks silently instead of
  sending an empty `--text`.
- Tests: `tests/test_freefall_cmd.py` extracts the exact `-c` one-liner from
  the .cmd and runs it against a fake client (intact round-trip for trailing
  backslashes, quotes, `&|<>^`, Unicode, a 5,000-char line; exit 2 for blank
  and quote-only), plus checks `list2cmdline` output against a
  CommandLineToArgvW implementation and the launcher's structure (no
  `set /p` read, no cmd-side escape loop). cmd.exe itself cannot run here,
  so the Start-menu path still deserves one manual smoke test on Windows.

## Response draft

Both bugs are fixed, plus the 1023-char `set /p` limit from #1292: the
launcher now reads your line with the bundled Python and hands it to the
client through Python's Windows argument encoding, so `open C:\`, quoted
paths ending in backslash, and long instructions all arrive exactly as
typed, and blank/quote-only lines just ask again. Please smoke-test the
Start-menu entry on Windows - cmd.exe can't run in our CI.
