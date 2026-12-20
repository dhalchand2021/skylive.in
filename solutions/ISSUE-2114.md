# ISSUE-2114: [bug] Linux install script fails because of a false positive in its own leak check

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2114
- **Status:** fixed
- **Dates:** reported 2026-12-17 (v0.3.0), fix here same day

## Summary

The AppImage install script scans its own build for absolute home paths —
and with `HOME=/root` it trips over its own false positive: the string
`/org/a11y/atspi/accessible/root` (the AT-SPI object path compiled into the
GTK client) contains `/root`, so the bare `-e "$HOME"` grep matches it and
`set -e` aborts the build.

## Why

`build-appimage.sh` greps for `$HOME` and `$ROOT` anywhere in the shipped
binaries. A path leak needs a path *prefix* — `/root/…`, never a bare
`/root` glued to the end of an unrelated constant.

## Fix (here)

```
-LEAKS=$(grep -rlF --binary-files=text -e "$HOME" -e "$ROOT" ...)
+LEAKS=$(grep -rlF --binary-files=text -e "$HOME/" -e "$ROOT/" ...)
```

A trailing slash is exactly the discriminator: real build paths continue
(`/root/.config/...`), the AT-SPI constant does not. `bash -n` clean; the
behaviour is pinned in `tests/test_t7_fixes.py::test_the_path_scan_requires_a_trailing_slash`
(pattern shape in the script + grep on fixture files with and without the
trailing context).

## For the reporter

Your local workaround (commenting the scan) disables a real guard — this
keeps the guard and removes the false positive.
