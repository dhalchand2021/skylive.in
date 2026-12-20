# Issue #282 — Windows: the chatgpt: provider refuses every Codex install (trust check is POSIX-only); doctor says "not found"

- Upstream: https://github.com/walidboulanouar/freefall/issues/282
- Status: **fixed on this branch**

## Verdict

Reproduced by inspection: `ownership_issue()` returned a refusal on Windows
(no `os.getuid`), so `find_codex()` bailed out before looking at any folder
and `chatgpt:` could never run, while the error message claimed only that
'no trusted CLI' was found.

Fixed on this branch (commit `07f5e67`):

- `src/freefall/providers/chatgpt.py`: `ownership_issue()` now returns None
  on Windows because a native check exists; `_safe_owner()` takes a Windows
  branch (`_windows_owner_ok`) that reads the file's owner SID with
  `GetNamedSecurityInfoW` and trusts only the current user, SYSTEM
  (`S-1-5-18`) or Administrators (`S-1-5-32-544`), failing closed; the
  predicate itself (`_sid_is_trusted`) is unit-tested.
- `find_codex()` probes `codex.exe` alongside `codex` on Windows and
  searches `~/.codex/bin`; the trimmed child `PATH` gains
  `%SystemRoot%\System32`.
- Tests: `tests/test_chatgpt_provider.py` (SID predicate, platform refusal
  only for platforms with neither check, Windows branch fail-closed).

The DACL is not parsed (owner half only, mirroring the POSIX check's first
step); a follow-up can add write-ACE inspection.

## Response draft

You're right that the trust check was POSIX-only: on Windows the provider
refused every install before even looking at the file. This branch now does
the native owner check (current user / SYSTEM / Administrators via
GetNamedSecurityInfoW, fail closed) and finds codex.exe in ~/.codex/bin and
on PATH. Give it a spin and tell us if doctor still says 'not found' - a
DACL-based write-ACE check can follow if the owner half proves too loose.
