# Upstream #128: Use the selected text as context for a request

https://github.com/walidboulanouar/freefall/issues/128 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — no `AXSelectedText` read anywhere in `app/Sources`.

**Where a PR would start:** client reads `kAXSelectedTextAttribute` of the focused element on talk-press, sends as `selection` in the request event (cap ~4k chars), popover chip UI, prompt block marked as untrusted screen content. No clipboard access by design.
