# Issue #1889 — Dry run: steps and summary say "Clicked" / "I clicked" though nothing was clicked

- Upstream: https://github.com/walidboulanouar/freefall/issues/1889
- Status: **fixed on this branch**

## Verdict

Confirmed: `Step.words(for:)` mapped command lines to past-tense words
without looking at `via`, so History showed 'Clicked'/'Typed' for
dry-run lines that never ran, reinforcing the model's own done text.

Fixed on this branch (commit `f6072db`): `words(for:via:)` renders the
action verbs in the would-form when the outcome's via is `dry-run`
('Would click', 'Would type "..."'), and `commandDone` passes the via
through. The summary half (the model's `done` text) is untouched: the
banner for 'nothing ran' is a UI design question for the app side.

## Response draft

Fixed for the step text: History now says 'Would click'/'Would type'
for dry-run lines instead of the past tense, so a reader can tell nothing
was sent. The second half - a banner when the model's own done summary
claims an action - is worth doing as app UI (the summary is the model's
words, and History already shows via); happy to review an approach that
prefixes the dry-run title rather than editing model text.
