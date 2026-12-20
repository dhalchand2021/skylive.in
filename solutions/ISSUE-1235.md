# Issue #1235 — bench --provider reports FAIL for reasoning models: the 20-token ping leaves content empty

- Upstream: https://github.com/walidboulanouar/freefall/issues/1235
- Status: **fixed on this branch**

## Verdict

Confirmed: `freefall bench`'s ping asks for 20 tokens with a 1.54 s
budget on a healthy MLX-served Qwen, so capable providers fail with 'no
text returned within the 20-token ping limit'.

Fixed on this branch (commit `217fc84`): the doctor ping budget in
`src/freefall/cli.py` is 512 tokens, enough for a real answer on slow
local hardware. Tests: `tests/test_doctor_ping.py` (11 passed).

## Response draft

Fixed: the ping budget is 512 tokens now, so a provider that answers in
1.5 seconds is no longer failed for 'no text within the 20-token limit'.
Thanks for the clean evidence that the provider was healthy all along.
