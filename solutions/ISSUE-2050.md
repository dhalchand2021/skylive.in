# Issue #2050 — Switching to Anthropic and saving the key leaves the brain stopped until Freefall is relaunched

- Upstream: https://github.com/walidboulanouar/freefall/issues/2050
- Status: **needs platform**

## Verdict

Deterministic app bug traced by the reporter: switching Models to a
recipient outside the stored disclosure consent makes
`brainSettingsChanged()` stop the brain and return WITHOUT connect() -
no disclosure window, no brain restart, stale control socket; the
subsequent key save takes the same path. Only a relaunch recovers (and
then consent starts the brain as expected). Swift app-side.

## Response draft

Your trace matches the code: the stop is correct (consent must cover
the new recipient) but the branch never resumes the flow - it must show
the updated disclosure and start the brain on acceptance, exactly like
first launch, instead of returning brainless. The stale control socket
is the same #1931 class of leftover (the brain-side now cleans up on
SIGTERM; here the app simply never started the new one). Needs a Mac
contributor; your local -> Anthropic -> save-key sequence is the
regression test, and checking pgrep after step 2 makes it mechanical.
