# Issue #1778 — Disclosure and consent treat gemini-decision and gemini-duplex as unknown vendors instead of Google

- Upstream: https://github.com/walidboulanouar/freefall/issues/1778
- Status: **fixed on this branch**

## Verdict

Confirmed: `Disclosure.swift`'s vendor switch mapped `gemini`, `google`,
`gemini-live`, `gemini-duplex` and `gemini-computer-use` to Google but not
`gemini-decision`, so the Decisions API safety check appeared as an
unknown vendor in session.created consent prompts.

Fixed on this branch (commit `2450735`): `gemini-decision` joins the
Google case in `app/Sources/FreefallCore/Disclosure.swift` (the other
helpers already had it). macOS CI compiles and tests the Swift package on
push.

## Response draft

Fixed: `gemini-decision` now discloses as Google alongside the other
gemini-* vendors, so consent prompts name Google instead of a raw vendor
id. The duplicate/unknown-vendor rows should disappear on the next macOS
build - thanks for tracing it to the exact switch.
