# Everyday requests benchmark

Run the deterministic benchmark from the repository root:

```powershell
python -m pytest -p no:cacheprovider -o addopts= tests/bench/everyday_requests/test_everyday_requests.py
```

It sends spoken-request-shaped `input.text.append` events through a real local
Freefall brain session and WebSocket. A fixed stub planner supplies the model
turns, and `FakeMac` simulates the desktop. The benchmark makes no provider
requests and does not require an API key. It checks the resulting app state,
whether an instant action avoided the planner, task completion, and accidental
repeated opens. It is a regression benchmark for the brain and protocol flow,
not a measurement of model quality or latency.

`RECORDED` in the test is the expected first-try result. Update it only when a
case's behavior intentionally changes, and update this document with the same
change. The published comparison supplies five of the everyday requests and
one request whose correct result is to decline; four additional requests are
project-selected. A still-page scroll is also kept as a regression sentinel,
so the current table includes eleven cases.

The fake desktop is specifically macOS-shaped. Windows behavior is covered by
the Windows background-prompt and session tests, including the rule that an
opened app or folder stays behind and UI Automation remains attached to the
user-selected target:

```powershell
python -m pytest -p no:cacheprovider -o addopts= tests/test_background_open_note.py tests/test_windows_background_prompt.py tests/test_windows_session.py
```

These Windows tests also use a stub planner and a local session; they do not
inject input into the user's desktop or require a live model subscription.
