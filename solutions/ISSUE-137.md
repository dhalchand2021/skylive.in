# Upstream #137: Fall back to a second model when the provider fails or rate-limits

https://github.com/walidboulanouar/freefall/issues/137 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Partial: Live backends have same-company `fallbacks()` (see #73 fix, `live/__init__.py`), but **planner** runs have no cross-provider retry on 429/5xx — `model_blip_retry` covers transient blips only (tests/test_model_blip_retry.py).

**Where a PR would start:** `brain/loop.py`/`server/session.py`: on provider rate-limit/5xx, retry once on a configured `fallback =` model (config key), mark in run log; keep safety gate untouched (model only plans).
