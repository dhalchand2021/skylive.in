# Issue #1884 — clients/core: use freefall-lines instead of a duplicate command parser

- Upstream: https://github.com/walidboulanouar/freefall/issues/1884
- Status: **needs platform**

## Verdict

Deduplication PR text: `clients/core/src/lines.rs` has its own command
parser while `freefall-lines` (clients/brain/lines) is the
Python-parity-tested grammar - two parsers can drift (aliases, unquoting,
Windows delete -> forwarddelete). The change routes core through a new
`parse_line_syntax` entry point and passes the session platform. Rust
build/test needs cargo, unavailable here.

## Response draft

Strongly agree with the direction: one grammar with parity tests beats
two that drift - the Windows `delete` -> `forwarddelete` rule is exactly
the kind of divergence that hides for months. Two review notes for the PR:
keep `parse_line_syntax` free of the element table (as you have it) so
the client can validate `#N` lines without a brain, and run the
freefall-lines parity suite plus the client tests in CI so the wiring is
proven, not assumed.
