# Upstream #148: Answer a confirmation by voice: "yes" or "no" while the countdown shows

https://github.com/walidboulanouar/freefall/issues/148 · Status: **feature request (help-wanted enhancement) — not implemented on current main**

---

**Verdict:** Not implemented (confirm pill is click-only; `agent.py` matches were unrelated).

**Where a PR would start:** while `confirm.request` is open, client STTs the mic once ("yes"/"no" via existing `decide` word forms — `decide/local.py` has word-form machinery), answers the pill; keep countdown semantics identical.
