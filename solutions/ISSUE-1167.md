# Issue #1167 — Freefall.app crashes at launch on macOS 27.2 when built with Xcode's macOS 27.3 SDK (`Date >=` is missing at runtime)

- Upstream: https://github.com/walidboulanouar/freefall/issues/1167
- Status: **triage**

## Verdict

macOS build/runtime crash: an app built with Xcode's macOS 27.3 SDK dies
at launch (`Date.>=` at 0x0 in `KeyPresence.has`, Shortcuts.swift:199)
because the 27.3 SDK's Foundation declares `Date.<=`/`Date.>=` as
`@backDeployed(before: macOS 27.2)` and the symbol is missing at runtime on
macOS 27.2. The reporter's root-cause analysis is precise; the fix is a
Swift source change (avoid the back-deployed operator - compare
`timeIntervalSinceReferenceDate` instead) plus possibly a deployment-target
adjustment, which needs a Swift toolchain to validate.

## Response draft

Your diagnosis looks right: the back-deployed `Date.>=` from the 27.3 SDK
has no runtime to land on under 27.2. Workaround in source: replace the
`Date` comparisons in `KeyPresence.has` (and any siblings) with
`timeIntervalSinceReferenceDate` comparisons, which are plain functions and
don't back-deploy. Happy to review that patch - Swift can't be compiled in
the sweep environment, so it needs a Mac contributor to verify both build
and launch.
