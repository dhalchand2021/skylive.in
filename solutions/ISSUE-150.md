# Upstream #150: Never-touch apps: black out chosen apps in every frame and refuse to act in them

https://github.com/walidboulanouar/freefall/issues/150 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — `exclude_bundle_ids` exists (capture filter, config/`capture`), but no blackout-in-frame + refuse-to-act list (matches found were unrelated).

**Where a PR would start:** union of exclude list + new `never_touch` config → client masks those windows' pixels before upload AND brain `gate` denies any line targeting them (defence in depth), disclosure text update.
