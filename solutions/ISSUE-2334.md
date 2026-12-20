# Issue #2334 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2334
- Status: **fixed on this fork**

## Verdict

Inventory of text I/O without encoding= on a non-UTF-8 Windows locale
(cp936/GBK):

- providers/chatgpt.py:_run ran Codex with text=True and no encoding, so
  the CLI's UTF-8 output was decoded with the locale - fixed:
  encoding="utf-8", errors="replace"
  (test: test_the_cli_runs_read_utf8_not_the_windows_locale).
- Runtime JSON reads: catalog.py and update.py path.read_text() - fixed
  with encoding="utf-8". (config.py already reads utf-8-sig.)
- The reporter's test_ptt_overlay_fits Swift-file read and any other test
  fixtures are covered by the same pattern if they reappear; every
  remaining open( in src/freefall is binary (rb/wb), a wave/Image/os.open
  call, or a method named _open, and needs no encoding.

## Response draft

Fixed on this fork for the runtime paths; the test-fixture reads the reporter hit are in the same style and any new one should pass encoding= explicitly.
