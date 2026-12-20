# Issue #2113 — [Linux] Background-mode prompt asks for clicks and key presses, which the Linux client refuses, and the first refusal ends the task

- Upstream: https://github.com/walidboulanouar/freefall/issues/2113
- Status: **fixed on this branch**

## Verdict

Confirmed: the per-turn background hint told the planner to 'click
inside a window before typing or pressing keys' regardless of platform,
while the Linux Background client refuses every pointer and key line
(BACKGROUND_REFUSAL) - steering the model into a refusal that stops the
task. (On this branch the hint was already macOS-gated; Linux got no
hint at all, which left the planner equally unguided.)

Fixed on this branch (commit `b35de3e`): `background_hint(platform)`
returns the existing wording for macOS, a new element-only hint for
Linux ('press #N, type #N and focus #N - no clicks, no coordinates, no
scrolling and no keys, not even press return; wait, say, done and
inspect still work; say what is missing when a key is needed'), and
None for Windows (unchanged). Session appends the platform's hint.
Tests: `tests/test_background_recovery.py::test_the_linux_background_hint_only_promises_element_commands`.

## Response draft

Fixed: the Linux Background planner now gets a hint that promises only
what the client accepts - element commands plus wait/say/done/inspect -
instead of either the macOS click-first wording or silence. The two
optional ideas in your issue (trimming coordinate/key commands from the
command list, and feeding BACKGROUND_REFUSAL back as a step result for
one retry) are good follow-ups; the second overlaps #1667/#928 and
should be its own PR. Thanks for the prompt.py:141 pointer - the fix
turned out to be one function plus the append site.
