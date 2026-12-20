# Issue #1084 — Tor Browser and Mullvad Browser are not recognised as browsers

- Upstream: https://github.com/walidboulanouar/freefall/issues/1084
- Status: **already fixed on main**

## Verdict

`instant.is_browser()` already covers every browser the issue lists:

```python
>>> from freefall.instant import is_browser
>>> [is_browser(n) for n in ("Tor Browser", "Mullvad Browser", "Mullvad VPN", "LibreWolf", "Floorp", "Waterfox")]
[True, True, False, True, True, True]
```

All five are in `_BROWSER_NAMES` (exact names, so "Mullvad" the VPN app
stays out — the negative case the issue asked for passes), and the
issue's caution about exact names is honoured. Reply-only.
