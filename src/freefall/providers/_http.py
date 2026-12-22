"""Small shared HTTP helpers for adapters (httpx only, no vendor SDKs)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import math
import time
from typing import Any, AsyncIterator

import httpx

from ..config import _is_loopback
from ..redact import redact_provider_text
from .base import ProviderError, StreamTiming

DEFAULT_TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0)
USER_AGENT = "freefall/0.1"
# One SSE event is buffered until the blank line that ends it. A server that
# opens an event and never ends it would otherwise grow this process's memory
# for as long as it keeps sending, so one event past this size is refused. The
# size is UTF-8 bytes, counted from the event's first line: one character can be
# four bytes, and the cap bounds memory rather than characters.
MAX_EVENT_BYTES = 4 * 1024 * 1024
PRECONNECT_TIMEOUT_S = 5.0
# A reply is complete at its last event ([DONE], message_stop), but the
# server still has to end the response, and a connection is only kept for
# the next request when its response was read to that end. The end follows
# the last event at once. A server that holds it back is waited for this
# long, once, then left alone for REPLY_END_RETRY_S.
REPLY_END_S = 0.25
REPLY_END_RETRY_S = 60.0
_no_reply_end: dict[str, float] = {}  # origin -> monotonic time until which its replies are not read to the end

# base URL -> (event loop, pooled client). An httpx.AsyncClient belongs to
# the loop that first used it (its pool holds loop-owned sockets and locks),
# so a client from a finished loop must never be handed to the next one: the
# CLI runs several asyncio.run() blocks in one process.
_clients: dict[str, tuple[asyncio.AbstractEventLoop, httpx.AsyncClient]] = {}


def _origin(url: str) -> str:
    """Keep local and remote pools separate without caching paths or query strings."""
    target = httpx.URL(url)
    return f"{target.scheme}://{target.netloc.decode('ascii')}"


def client(base_url: str = "") -> httpx.AsyncClient:
    """One pooled client per base URL and event loop so TLS sessions are reused."""
    loop = asyncio.get_running_loop()
    entry = _clients.get(base_url)
    if entry is None or entry[0] is not loop or entry[1].is_closed:
        # Match doctor: a local model should not require NO_PROXY to be reachable.
        c = httpx.AsyncClient(
            timeout=DEFAULT_TIMEOUT,
            headers={"user-agent": USER_AGENT},
            trust_env=not _is_loopback(httpx.URL(base_url).host),
        )
        _clients[base_url] = (loop, c)
    else:
        c = entry[1]
    return c


async def preconnect(base_url: str) -> None:
    """Open the pooled connection to a remote host before a request needs it,
    or keep an open one from expiring (httpx drops an idle one after 5 s).
    Sends a bare HEAD for "/": no key, no path, nothing about the user. A
    failure changes nothing: the request itself connects and reports it."""
    target = httpx.URL(base_url)
    if target.scheme != "https" or _is_loopback(target.host):
        return
    try:
        await client(base_url).head(f"{_origin(base_url)}/", timeout=PRECONNECT_TIMEOUT_S)
    except httpx.HTTPError:
        pass


async def aclose_all() -> None:
    """Close this loop's pooled clients. Clients from another loop cannot be
    closed safely from here; they are dropped and reclaimed by the GC."""
    loop = asyncio.get_running_loop()
    for key in [k for k, (owner, _) in _clients.items() if owner is loop]:
        await _clients.pop(key)[1].aclose()


def _safe_error_text(body: bytes, limit: int = 400) -> str:
    """Error message only, with credentials scrubbed. Drops account ids and
    other echoed fields; keeps the error code when the body has one."""
    text = body.decode("utf-8", "replace")
    try:
        data = json.loads(text)
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, list) and err and isinstance(err[0], dict):
            err = err[0].get("error", err[0])
        if isinstance(err, dict):
            text = str(err.get("message") or err.get("type") or err.get("status") or err)
            code = err.get("code") or err.get("status")
            if isinstance(code, (str, int)) and str(code) not in text:
                # After the message, not before: "invalid_api_key: Incorrect..."
                # reads to redact() as "api_key: <value>" and loses a word.
                text = f"{text} ({code})"
        else:
            text = str(err)
    except (ValueError, AttributeError):
        pass
    # Scrub before cutting, so a key is never left half-visible at the limit.
    return redact_provider_text(text)[:limit]


async def read_to_end(rest: AsyncIterator[Any], url: str | httpx.URL) -> None:
    """Call after the last event of a reply, with what is left to iterate.

    Stopping there left the response unread, so the connection was closed
    and every planner turn opened a new one: a TCP and a TLS handshake
    before each request. Reading the rest (the end of the response, nothing
    more) keeps the connection for the next turn. HTTPS only: without a TLS
    handshake a new connection costs next to nothing, so a local server is
    read exactly as before. The reply is already complete, so nothing here
    fails or holds it: see REPLY_END_S."""
    target = httpx.URL(url)
    if target.scheme != "https":
        return
    origin = _origin(str(target))
    if _no_reply_end.get(origin, 0.0) > time.monotonic():
        return
    try:
        async with asyncio.timeout(REPLY_END_S):
            async for _ in rest:
                pass
    except TimeoutError:
        _no_reply_end[origin] = time.monotonic() + REPLY_END_RETRY_S
    except Exception:
        pass  # a connection that broke after the last event is simply not reused


async def _sse_data(resp: httpx.Response, timing: StreamTiming | None = None) -> AsyncIterator[str | None]:
    """Mark event boundaries with None, including a missing final blank line."""
    first_line = True
    done = False
    lines = resp.aiter_lines()
    async for line in lines:
        if first_line:
            line = line.removeprefix("\ufeff")
            first_line = False
        if not line:
            yield None
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                done = True
                await read_to_end(lines, resp.url)
                break
            if data:
                yield data
    yield None
    # After the last event: it may still bring the stop reason (#1970).
    if done and timing:
        timing.mark_end()


async def sse_json(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict[str, Any],
    timing: StreamTiming | None = None,
    base_url: str = "",
) -> AsyncIterator[dict[str, Any]]:
    """POST `payload` and yield each SSE `data:` JSON object as it arrives."""
    c = client(base_url or _origin(url))
    async with c.stream("POST", url, headers=headers, json=payload) as resp:
        if timing:
            timing.mark_headers()
        if resp.status_code >= 400:
            body = await resp.aread()
            raise ProviderError(
                f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(body)}",
                status=resp.status_code,
                retry_after=_parse_retry_after(resp.headers.get("retry-after")),
            )
        pending: list[str] = []
        pending_bytes = 0

        def buffer(fragment: str) -> None:
            """Hold one more line of an event that has not ended yet.

            The count is UTF-8 bytes, not characters: one character can be four
            bytes, and the cap exists to bound what this process holds, so the
            first fragment counts too (a single line can be the whole event).
            """
            nonlocal pending_bytes
            pending.append(fragment)
            pending_bytes += len(fragment.encode("utf-8", "surrogatepass")) + 1  # + its newline
            if pending_bytes > MAX_EVENT_BYTES:
                raise ProviderError(
                    f"{httpx.URL(url).host}: one streamed event passed "
                    f"{MAX_EVENT_BYTES // 2**20} MB without ending, so the stream was refused"
                )

        async for data in _sse_data(resp, timing):
            if data is None:
                if not pending:
                    continue
                raw = "\n".join(pending)
                pending.clear()
                pending_bytes = 0
            elif pending:
                buffer(data)
                continue
            else:
                # Some compatible servers omit separators between complete objects.
                raw = data
            try:
                event = json.loads(raw)
            except json.JSONDecodeError as exc:
                # Only an incomplete first line can continue after a newline.
                if data is not None and exc.pos == len(raw):
                    buffer(data)
                continue
            if isinstance(event, dict):
                yield event


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    raw = value.strip()
    if not raw:
        return None
    try:
        secs = float(raw)
    except ValueError:
        try:
            dt = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError):
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta) if math.isfinite(delta) else None
    return secs if math.isfinite(secs) and secs >= 0 else None


async def post_json(
    url: str, *, headers: dict[str, str], payload: dict[str, Any], base_url: str = "", timeout: float | None = None
) -> dict[str, Any]:
    c = client(base_url or _origin(url))
    resp = await c.post(url, headers=headers, json=payload, timeout=timeout or DEFAULT_TIMEOUT)
    if resp.status_code >= 400:
        raise ProviderError(
            f"HTTP {resp.status_code} from {httpx.URL(url).host}: {_safe_error_text(resp.content)}",
            status=resp.status_code,
            retry_after=_parse_retry_after(resp.headers.get("retry-after")),
        )
    try:
        data = resp.json()
    except (ValueError, UnicodeDecodeError):
        kind = (resp.headers.get("content-type", "").split(";")[0].strip() or "no content type")[:80]
        raise ProviderError(
            f"HTTP {resp.status_code} from {httpx.URL(url).host}: reply was not valid JSON (reply type {kind})",
            status=resp.status_code,
        ) from None
    if not isinstance(data, dict):
        raise ProviderError(f"unexpected response from {httpx.URL(url).host}", status=resp.status_code)
    return data
