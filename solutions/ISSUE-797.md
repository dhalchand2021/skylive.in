# Issue #797 — Windows MSI build fails when the checkout or CARGO_HOME path contains spaces

- Upstream: https://github.com/walidboulanouar/freefall/issues/797
- Status: **needs platform**

## Verdict

Windows build bug: the MSI build fails during Cargo's compiler probe when
`RUSTFLAGS`/`CARGO_HOME` (or the profile path) contain spaces - argument
quoting in the build script/MSI WiX custom actions. Needs a Windows
machine with cargo to reproduce and verify the quoting fix; this
environment has neither.

## Response draft

Space-in-path builds break argument quoting before the Python download
step. Suggested fix: quote every `RUSTFLAGS`/`CARGO_HOME` expansion in the
MSI build script (and prefer `CARGO_ENCODED_RUSTFLAGS`, which sidesteps
shell splitting). Needs someone on Windows with cargo to confirm - we can't
run the MSI build here.
