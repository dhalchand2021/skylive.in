# Issue #2268 — freefall

- Upstream: https://github.com/walidboulanouar/freefall/issues/2268
- Status: **fixed on this fork**

## Verdict

run_task's mode argument is documented as per-task (mcp/__init__.py:152)
while freefall_set_mode is the session-wide change and refuses while a task
runs (server/session.py:1762). But start() did self.mode = mode or
self.mode and only restored it when self.brain(...) raised, so a successful
run_task(mode=...) left the session in the requested mode and the next call
with mode empty inherited it. start_instant had the same write with no
restore at all.

Fixed: a truthy mode records the session's previous mode
(self._mode_restore), and _end_mode_override() puts it back when the task
ends - after remember() so task history still records the mode the task ran
in - on all three endings: the model-plan path, instant completion, and
cancellation. A failed self.brain(...) also clears the marker. Test:
test_run_task_mode_covers_one_task_only in tests/test_server.py runs an
instant with mode=dry-run inside a background session and asserts the
session reads background again after.

## Response draft

Fixed on this fork - the override now lasts exactly one task, on every ending path.
