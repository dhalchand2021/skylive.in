# Issue #1000 — doctor reports "All good" when a local model list has no usable IDs

- Upstream: https://github.com/walidboulanouar/freefall/issues/1000
- Status: **fixed on this branch**

## Verdict

The bug was real: `_local_server_status` counted `len(data)` even when no
entry carried a usable model id, so a 200 with `[None, {}, {"id": 42},
{"id": "   "}]` read "reachable … (4 models)" and `_local_up` counted the
server as up. `freefall doctor` then printed "All good".

## Fix

`src/freefall/cli.py`, `_local_server_status`: only entries that are dicts
with a non-blank string `id` are counted:

```python
usable = sum(
    1
    for row in data
    if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].strip()
)
return f"reachable at {url} ({usable} models)"
```

`_local_up` already treats "(0 models)" as not up, so an invalid list now
falls into the existing zero-model guidance.

## Test

`tests/test_doctor_selected_local.py`: added the issue's case
(`"invalid model rows"`) to `BROKEN`, parametrized over ollama, lmstudio and
vllm. 25 tests pass.
