# ISSUE-2124: [bug] ChatGPT provider sign-in fails on macOS with nvm-installed Codex CLI

- **Upstream:** https://github.com/walidboulanouar/freefall/issues/2124
- **Status:** fixed
- **Dates:** reported 2026-12-17 (v0.3.0), fix here same day

## Summary

`find_codex` picks the *first trusted* `codex` on disk — the nvm-managed
npm wrapper — even when that install is broken (its native binary was
missing: `vendor/.../codex: No such file or directory` on every run).
Freefall read the exit 1 as "not signed in", so sign-in could never
complete, while the working Codex CLI bundled with the ChatGPT desktop app
sat unused at `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin`.

## Why

Trustworthy ≠ working. `trusted_executable` proves nobody else can replace
the file; it says nothing about whether the wrapper can *run*.

## Fix (here)

- `_codex_runs`: a candidate must answer `codex --version` with exit 0
  (cached per path, `child_env` so the check sees the same environment the
  real commands will; a slow start keeps the candidate — only a fast,
  clean failure proves the wrapper is broken).
- `_candidate_dirs` now includes the ChatGPT-app bundled `codex-cli/bin`
  as a fallback folder.
- Behaviour pinned in `tests/test_t7_fixes.py`: a broken wrapper earlier in
  the search order is skipped for a working one later, and the bundle folder
  is a candidate.

## For the reporter

If your nvm install is still broken, `npm i -g @openai/codex` in that
version's prefix repairs it — but Freefall no longer depends on that.
