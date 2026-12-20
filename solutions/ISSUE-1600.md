# Issue #1600 — macOS: configure a local HTTP proxy for ChatGPT plan users

- Upstream: https://github.com/walidboulanouar/freefall/issues/1600
- Status: **triage**

## Verdict

Single observation: with a macOS system HTTP proxy, the app-detected
Codex CLI timed out until HTTP_PROXY/HTTPS_PROXY/NO_PROXY were set
explicitly in the launching environment. The Codex child gets a trimmed
environment that keeps proxy vars from the brain's env
(`chatgpt.py::_ENV_KEEP`), but a GUI-launched brain doesn't inherit a
shell's proxy settings, and system-scoped proxies aren't read at all.

## Response draft

Plausible and consistent with the code: the Codex child inherits proxy
variables from the brain's environment, and a GUI app doesn't see your
shell's exports (nor the system-scoped proxy). Short term: export
HTTP_PROXY/HTTPS_PROXY/NO_PROXY where you launch the brain. Longer term
the app could read macOS's system proxy config and pass it to the brain -
worth a feature issue if the short term works for you.
