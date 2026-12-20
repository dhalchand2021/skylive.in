# Issue #1479 — Source builds on macOS 13 (Swift 5.8 Command Line Tools)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1479
- Status: **triage**

## Verdict

Offer to lower the source-build floor to macOS 13 (Swift 5.8 CLT): the
reporter enumerates what blocks it today (install.sh refuses <14/<Swift 6,
Package.swift wants SwiftPM 6.0). A maintainer decision on the supported
floor - CI matrix, UI framework availability (SwiftUI features), and who
tests releases - not a defect.

## Response draft

Thanks for mapping exactly what pins the floor (install.sh checks,
SwiftPM 6.0, SwiftUI APIs). The maintainer call is whether macOS 13 stays
unsupported for releases while source builds are allowed to try - a
pragmatic middle is: don't refuse in install.sh below 14, document
'unsupported but may work', and let your PR prove it on 13.6. CI would
still gate releases on 14+.
