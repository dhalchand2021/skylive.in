# Upstream #159: Translate the Mac app's interface (String Catalog), starting with a few languages

https://github.com/walidboulanouar/freefall/issues/159 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented — no `.xcstrings`/Localizable catalogs in `app/`.

**Where a PR would start:** enable String Catalog (`Localizable.xcstrings`) target, extract literals from `OnboardingView`/`SettingsView` first, ship `en`+`fr`+`zh-Hans` (demand from #2106/#1994), runtime switch in Settings ▸ Language; CI step to check catalog completeness.
