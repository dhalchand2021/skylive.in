# Upstream #152: Spend meter and a daily budget cap

https://github.com/walidboulanouar/freefall/issues/152 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented (matches were `max_turns` budget wording, not money).

**Where a PR would start:** token/price table per model (docs issue #162 wants the same data), accumulate in `RunResult`/session, config `daily_cap_usd`, refuse new tasks past cap with a clear message; report in popover + run log.
