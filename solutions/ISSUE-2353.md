# Issue #2353 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2353
- Status: **triage**

## Verdict

Linux preview report: no GUI (documented preview state) and a local Ollama
planner timing out on non-instant commands. The timeout is the interesting
half: it matches a planner/model-size mismatch or an Ollama server that is
not answering, not a Freefall refusal - but no brain log or ollama ps
output is attached.

## Response draft

Triage: needs the brain log for one timing-out command and ollama ps (is the model loaded?) to separate a slow local model from a misconfigured endpoint. The no-GUI half is the documented Linux preview state.
