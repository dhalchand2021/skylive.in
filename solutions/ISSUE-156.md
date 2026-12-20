# Upstream #156: `freefall://` links that open the popover with a request filled in

https://github.com/walidboulanouar/freefall/issues/156 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — no `freefall://` URL scheme (`grep freefall://` empty).

**Where a PR würde start:** `Info.plist` CFBundleURLTypes + `application(_:open:)` in the app delegate → open popover with text prefilled (the popover field state already exists); handoff to brain on click of Ask.
