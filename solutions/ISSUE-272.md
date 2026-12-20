# Issue #272 — Support offline Russian and English transcription with GigaAM v4

- Upstream: https://github.com/walidboulanouar/freefall/issues/272
- Status: **triage**

## Verdict

Feature request: optional GigaAM v4 RNN-T int8 via sherpa-onnx for local
bilingual (Russian/English) push-to-talk, as a pinned extra with explicit
model files and no auto-download. Direction fits Freefall's offline/local
goals, but it adds a native runtime dependency (sherpa-onnx) and a model
licensing question; the repo's rule so far has been no new dependencies for
the brain. Belongs on the roadmap for a maintainer decision, ideally with a
volunteer owning the adapter.

## Response draft

Local bilingual STT is exactly what the offline-voice thread wants, but
sherpa-onnx is a new native dependency and GigaAM's licensing needs a check
before we promise anything. Suggest keeping this as the tracking issue: a
pinned `.[gigaam]` extra, model files fetched by the user (no auto-download),
adapter behind the existing STT interface - and a maintainer call on whether
the dependency is acceptable.
