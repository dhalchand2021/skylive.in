# Development status — 2026-12-21

## Verified on Windows

- Current checkout: `irfan/fix-multiline-parser` at
  `8fc22dd0255aebf05d1aa777dd2920ebdcdd472a`.
- The worktree was already dirty; existing tracked and untracked work was
  preserved. The current changes are not committed.
- `.venv313` is present, uses Python 3.13.17, and `pip check` reports no
  broken requirements.
- Ollama is available with `qwen2.5vl:7b`, `llava:7b`, and `qwen2.5:7b`.
- A final JUnit-backed full Python run reported 5,157 tests: 5,034 passed,
  123 skipped and zero failed.
- The Rust client workspace passed, including the Windows client and gate
  parity tests. One release-only timing test remains intentionally ignored
  in the debug workspace run.
- Focused installer and MSI tests passed on Windows with the existing Git
  Bash `sh.exe`; no system-wide dependency was installed.
- Python 3.13.17 and Ollama are available. Python dependency consistency passed.
- Focused functional run — 148 passed, 3 skipped.
- Windows keyboard and typing tests — 34 passed.
- Windows display and microphone diagnostics — 11 passed.
- Data-folder reporting tests — 4 passed.
- Task query, update and failure-message tests — 26 passed.
- Local Qwen described a synthetic image through the Ollama adapter and
  through a Freefall dry-run. Model responses can vary.
- The optional local vision test passed when enabled and skips by default.
- A real local Ollama text-only dry-run completed a two-sentence request
  as three commands (`say hello`, `say goodbye`, `done`) with no screen
  frames sent to the text-only model.
- Real Windows mouse injection was corrected to match the Rust client's
  absolute-coordinate formula and verified by moving to `(1,1)` and restoring
  the original cursor exactly.
- Windows `open` commands now launch only a fixed safe allowlist
  (`Notepad`, `Calculator`, `Explorer`) without a shell. A real Notepad
  launch was verified and the exact process PID was stopped. Repeating the
  same open command is now stopped after two launches instead of running
  indefinitely.
- The local STT runtime is not installed (`onnx_asr`, `onnxruntime`, and
  `numpy` are absent), no loopback Whisper server answered, and the optional
  `sounddevice` microphone package is absent.
- Windows system SAPI produced a real 134,286-byte WAV, but Freefall has no
  local TTS integration.

These are separate runs and may overlap. The counts should not be added
together as a unique test total.

## Outstanding

The historical full-run report is stale. The current full Python run and
Rust workspace are passing. The remaining work is to review the broader
repository changes, run packaging checks where the required host tools are
available, and verify supported applications with user-approved test data.

## Next priorities

1. Review the existing dirty-worktree changes before further edits.
2. Run the Windows MSI build and installer checks with the required host
   tools when authorized.
3. Test supported applications on Windows with user-approved test data.
4. Keep the local vision smoke test and Windows guide current.

See [task flow](task-flow.md) and [Windows development](windows-local-development.md).
