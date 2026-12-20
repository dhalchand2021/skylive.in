# Issue #1492 — Error: "Model not Found"

- Upstream: https://github.com/walidboulanouar/freefall/issues/1492
- Status: **triage**

## Verdict

Support report: 'Model not Found' with a screenshot only - no provider
spec, config or log lines. The brain already names the requested model and
where it was set on 404s (`model_not_found_hint` in
`src/freefall/providers/_http.py`), which is the message this report needs
to include.

## Response draft

The 404 message now says which model was asked for and where it's set
(config `provider = "vendor:model"` vs Settings > Models). Please resend
the failing line from the brain window verbatim plus your `provider` /
`model` settings - that will show whether the name is mistyped or the
server dropped the model.
