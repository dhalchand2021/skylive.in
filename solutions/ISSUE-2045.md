# Issue #2045 — macOS shows the same sharing message for cloud planning and cloud transcription alone

- Upstream: https://github.com/walidboulanouar/freefall/issues/2045
- Status: **needs platform**

## Verdict

The connected-Mac indicator collapses roles: OpenAI planner + Ollama
STT and Ollama planner + OpenAI STT both show 'Sending your screen, voice
and app text to OpenAI' - the menu title names one company for what are
two different data paths (screen goes to the planner, voice to the STT).
Swift disclosure text in AppState.swift needs the role split.

## Response draft

The disclosure should name each path with its destination: 'Screen to
Ollama (local), voice to OpenAI' or two lines - a single company name is
actively misleading when it is only half right, and it undermines the
whole point of the disclosure. The data is already there (planner spec vs
stt spec); the title builder just joins them into one name. A Mac
contributor can split it, and the synthetic session.created replay you
used is the test.
