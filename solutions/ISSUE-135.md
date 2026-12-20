# Upstream #135: Browser lane: act on web pages through the browser's DevTools protocol (opt-in)

https://github.com/walidboulanouar/freefall/issues/135 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — no CDP/DevTools lane in `src/freefall/`.

**Where a PR would start:** opt-in config `browser = "cdp"`, connect to `http://127.0.0.1:9222` debugging port, new `tab`-class commands behind the same gate + dry-run default; keep it out of frame capture entirely (privacy).
