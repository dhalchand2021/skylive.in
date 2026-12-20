# Issue #965 — config: `_coerce(list[str])` preserves whitespace around commas

- Upstream: https://github.com/walidboulanouar/freefall/issues/965
- Status: **already fixed on main**

## Verdict

The reported code (`[p for p in raw.split(",") if p]`) is gone: current
`src/freefall/config.py` line 463 already does

```python
return [p.strip() for p in raw.split(",") if p.strip()]
```

which is exactly the issue's suggested fix (strip each item, drop empties).
`FREEFALL_EXCLUDE_BUNDLE_IDS="a, b"` now yields `["a", "b"]`. Reply-only.
