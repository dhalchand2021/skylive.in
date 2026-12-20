# Upstream #155: macOS Shortcuts actions: "Ask Freefall" and "Run routine"

https://github.com/walidboulanouar/freefall/issues/155 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — no App Intents/Shortcuts definitions in `app/Sources`.

**Where a PR would start:** `AppIntents` framework intents (`AskFreefall`, `RunRoutine`) calling the same AppState entry points as the popover; entitlement + `NSUserActivity` donation; tests via `FreefallApp --render-onboarding`-style headless harness.
