# Issue #1225 — Linux: 1920 px screenshots time out with local Ollama models

- Upstream: https://github.com/walidboulanouar/freefall/issues/1225
- Status: **already fixed**

## Verdict

Linux timeout report: 1920 px screenshots against local Ollama hit
ReadTimeout at the default budget. Current main already treats this case:
`src/freefall/providers/_http.py` gives loopback servers `LOCAL_TIMEOUT`
(connect 10 s, read 300 s) with a comment citing this issue by number -
'a model server on this computer may need well over a minute before its
first token ... most of it reading a large screenshot (public #1225)'.
`timeout_for()` routes any loopback base URL to it.

## Response draft

Already fixed on main: loopback model servers get a 300-second read
timeout specifically for big local screenshots (the comment in
providers/_http.py cites #1225). Pull current main or wait for the next
release and the 1920 px Ollama questions should stop timing out. If a run
still dies with ReadTimeout, say which provider spec and we'll look at the
route.
