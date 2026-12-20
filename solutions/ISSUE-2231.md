# Issue #2231 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2231
- Status: **triage**

## Verdict

Feature request: a configurable delay between typed characters, with a
recommended safe default, so a runaway agent cannot type a malicious
command before the user hits Esc twice. The reporter points at the existing
infrastructure (clients/windows/src/keys.rs#L189) and argues the delay
should only ever be increased.

No Python-side change is implied: the typing delay lives in the platform
clients (Rust/Windows here), which this sweep does not build. The idea is
sound and cheap to wire to a setting once a maintainer picks the default
and the config key.

## Response draft

Feature request - needs a maintainer decision on the setting name and the recommended default before an implementation (platform client work).
