# Issue #1727 — macOS: using claude: instead of anthropic: makes the app override the configured model

- Upstream: https://github.com/walidboulanouar/freefall/issues/1727
- Status: **fixed on this branch**

## Verdict

Reproduced with the reporter's snippet: `_service()` compared raw vendor
names, so with config `provider = "claude:claude-sonnet-5-5"` and the app
on `anthropic:claude-haiku-5-5`, the same-company rule missed and the app
overrode the config with the 'another service' note - while `anthropic:`
spelling kept the config.

Fixed on this branch (commit `d7bac19`): `_service()` in
`src/freefall/config.py` canonicalises vendor aliases before comparing
(claude->anthropic, google/gemini-*->gemini, openai-*->openai), and
`tests/test_app_provider.py::test_the_config_wins_only_on_the_same_company`
gains the claude/anthropic rows the reporter suggested.

## Response draft

Fixed: vendor aliases now compare as one service in the app-provider
rule, so `claude:` and `anthropic:` spellings both let your config's model
win - the 'another service' note only appears when the company really
differs. Your repro snippet and table suggestion were spot on; both rows
are in the test now.
