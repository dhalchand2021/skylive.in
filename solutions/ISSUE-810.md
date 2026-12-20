# Issue #810 — the brain is not working

- Upstream: https://github.com/walidboulanouar/freefall/issues/810
- Status: **triage**

## Verdict

Support/environment report: an enterprise Windows policy
(`VerifiedAndReputableDesktop`) blocks unsigned Python extension modules
(`_overlapped.pyd`, `_asyncio.pyd`), so the bundled brain cannot start.
This is a deployment/signing constraint (the release binaries need
signing or an org allow-list), not a code defect in the brain.

## Response draft

Your analysis is right: the policy blocks unsigned `.pyd` files, so the
bundled Python can't load. Two outs: (a) ask your admin to allow-list the
Freefall install folder, or (b) use the signed release build once the
publisher signs the Python runtime. We can't change enterprise policy from
the repo - tracking signing coverage is the upstream action item.
