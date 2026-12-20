# Upstream #151: Fill a saved login without the model ever seeing it

https://github.com/walidboulanouar/freefall/issues/151 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented (SecureFieldMask only *hides* password fields from frames — privacy, not fill).

**Where a PR would start:** OS keychain-backed store `freefall login add <site>`, client resolves `login <site>` line locally and types via ax/keystrokes WITHOUT the value ever entering the brain (value travels client-side only; brain sees `login ****`), gate treats it like `type` for confirm.
