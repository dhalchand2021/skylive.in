# Issue #2497 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2497
- Status: **needs platform**

## Verdict

The Windows 10 v0.3.0 MSI reports `speech-model status` =
`needs-runtime` for every on-device model (`parakeet:v3`, `canary:180m-flash`,
`whisper:small`, `whisper:turbo`): the bundled brain Python in the MSI does
not carry the `local-stt` extra (onnxruntime and friends), so no speech
model can run. Related STT work on this branch is #1861/#1959/#2156
(Parakeet download/revisions), but none of it helps until the MSI ships the
runtime.

Building and validating a Windows MSI (Python packaging, onnxruntime
wheels, code signing) needs a Windows builder; this branch's verification
is the offline suite plus the tools it can run. The change itself is
understood - add the `local-stt` extra to the MSI brain environment - but
an unverified Windows build is worse than none.

## Response draft

Needs a platform: the MSI's bundled brain simply lacks the `local-stt`
extra (onnxruntime), so `speech-model status` correctly reports
`needs-runtime`. Building a new MSI needs a Windows builder; we cannot
produce or verify one from here. Happy to review a PR that adds the extra
to the Windows packaging script.
