# Everyday requests on the first try

This benchmark checks how Freefall handles ten requests in Background mode.
It sends text marked as spoken to a real brain session over a local WebSocket.
A scripted planner supplies fixed replies when needed. A simulated Mac runs the
commands and returns synthetic frames. No microphone, screen access, real input
or model key is needed.

## Reproduce the score

Install the [Python development dependencies](../../../CONTRIBUTING.md#setup).
Both `pytest` and `make ci` include this benchmark. CI runs it on macOS,
Linux and Windows with output capture enabled, so the summary can be hidden.
If `test_everyday_request_first_try` fails, rerun the whole folder with
`-s` from the repository root.

### macOS and Linux

```sh
.venv/bin/python -m pytest -s tests/bench/everyday_requests
```

### Windows PowerShell

```powershell
.\.venv\Scripts\python.exe -m pytest -s tests/bench/everyday_requests
```

## Read the output

The `-s` flag shows the commands, outcome and any reason a case failed. Look
for this summary line above the pytest totals.

```text
everyday requests, first try with a stub model: 10/10; still page: True
```

Check the pytest totals and exit status too. Other tests in the folder can
fail even when the ten requests and the still page all pass.

The ten requests include five failures reported in a public comparison of
Freefall 0.3.0 on 17 December 2026, one request the comparison says to
decline, and four requests added by Freefall. The comparison did not publish
its full list or exact setups. Freefall chose the starting apps from the
descriptions. For example, the reload case uses TextEdit for “a text editor”.

A single request can take several planner turns. The score measures the
brain and simulated client with fixed replies. It cannot predict a live
model's success rate or speech recognition accuracy.

The still page is a separate control. On a page that cannot scroll, Freefall
should report that nothing moved and avoid marking the task done. That is why
a stopped task can earn `True` here.

## Investigate a changed result

To isolate a case, use its pytest node ID. These commands replay the still
page. It starts like `scroll-down` except that `page_scrolls` is false.

### macOS and Linux

```sh
.venv/bin/python -m pytest -s 'tests/bench/everyday_requests/test_everyday_requests.py::test_everyday_request_first_try[scroll-down-still-page]'
```

### Windows PowerShell

```powershell
.\.venv\Scripts\python.exe -m pytest -s "tests/bench/everyday_requests/test_everyday_requests.py::test_everyday_request_first_try[scroll-down-still-page]"
```

### Trace the result

1. Find the request in [everyday_cases.py](everyday_cases.py). Check the
   starting state (`front`, `running`, `page_scrolls`), then compare the
   printed commands and outcome with the scripted turns and scoring check.
2. Inspect [FakeMac](everyday_mac.py) to see
   what each command changed. In Background mode, an app can receive keys
   while another app remains in front.
   If the commands match but `Outcome` still shows `active`, rerun the
   folder. Before changing `RECORDED`, check whether the client received
   the final `task.updated` event (`done` or `stopped`). See
   [#2283](https://github.com/walidboulanouar/freefall/issues/2283).
3. Check the summary from a full run. It needs all ten requests and the
   control in the same run. The [test harness](test_everyday_requests.py)
   compares each result with `RECORDED`, so even an improvement can fail the
   test. If the change is intentional, update the affected entry and this
   page together and explain what changed.
