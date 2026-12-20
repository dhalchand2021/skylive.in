# Issue #2252 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2252
- Status: **fixed on this fork**

## Verdict

The reporter's line numbers pointed at the deny regexes in safety/gate.py
rather than decide/local.py, but the claim underneath held: a UI toolkit
writes `apiKey`, `myPin` and `deleteButton` as one word, and no word
boundary can see inside it, so both word layers read nothing - the fast
path answered `fast=True` for `apiKey`/`sshKey`/`myPin` and `risky()`
answered False for `deleteButton`/`sendAll`.

Fixed at the single place every reader goes through: `normalize()`
(decide/local.py) now puts a space at every camelCase hump between the
NFKC fold and the case fold (`_CAMEL`: `(?<=[a-z0-9])(?=[A-Z])` plus the
`HTTPServer` rule), so `readings()`, `risky()`, `fast_name_ok` and the
floor all see `api key`, `my pin` and `delete button` as the words they
are. Fullwidth input still folds first (`ＤｅｌｅｔｅＢｕｔｔｏｎ` splits
too), the deny regexes are untouched, and benign names
(`SettingsButton`, `SenderName`) stay on the fast path.

Tests in tests/test_risk_word_forms.py and tests/test_gate_fast_path.py:
the issue's names now fail closed, the floor picks up a `deleteAll`
button, and benign camelCase names remain fast and not risky.

## Response draft

Fixed: the word lists now split camelCase humps before matching, so apiKey, sshKey, myPin fail the fast path and deleteButton/sendAll read as risky, while SettingsButton and friends stay benign. The deny regexes themselves were never the problem and are unchanged.
