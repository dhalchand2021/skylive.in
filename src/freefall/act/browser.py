"""Browser lane (#135): list a web page's elements over DevTools, then act.

Opt-in only. The user starts a Chromium-based browser themselves with remote
debugging on (`--remote-debugging-port=<port>`) and a profile made for
Freefall, then sets `browser_lane = "127.0.0.1:<port>"` (config or
FREEFALL_BROWSER_LANE). Freefall never launches or attaches to a browser on
its own, and with the lane off (the default) nothing connects anywhere.

It asks the active tab for its visible interactive elements (role, name,
value, box) and returns them as an `ElementTable` with `source: "page"`, in
page coordinates the caller maps onto the frame. Password inputs are
excluded in the page script itself — their values are never read, and the
rows never reach a model. `press #N` / `focus #N` on a page row clicks or
focuses it through CDP input events at its centre, `type #N "text"` sets it
through the keyboard; after each action the lane waits for the page to
settle (network idle + layout quiet, capped) before the next frame. Every
line still goes through the safety gate first (see `server/dispatch.py`):
checkout/pay/submit ask exactly like on-screen clicks, Dry-run only plans,
and Esc twice cancels pending page actions.

Loopback only: a non-loopback host is refused before any connection, using
the same check as config URLs (`config._is_loopback`), so a name that merely
sounds local cannot resolve off this Mac. The debugging port is a powerful
endpoint (anyone who can talk to it owns the browser profile), which is why
the lane stays off unless the user turns it on for a profile they created.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from urllib.parse import urlsplit
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx
from websockets.asyncio.client import connect

from ..config import _is_loopback
from ..decide.local import readings
from ..elements import ElementTable
from ..safety.gate import SENSITIVE_FIELD

# The page-side reader. Runs in the active tab via Runtime.evaluate. It
# collects visible, enabled-or-disabled interactive elements with a name or
# value, in viewport coordinates, and returns plain JSON. Password fields
# are skipped before any value is read; `type=password` elements never
# appear in the result at all. Text values are capped here and again when
# the table is built.
_PAGE_SCRIPT = """
(() => {
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return null;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return null;
    return r;
  };
  const nameOf = (el) =>
    el.getAttribute('aria-label') ||
    (el.id && document.querySelector(`label[for="${CSS.escape(el.id)}"]`)?.textContent) ||
    el.closest('label')?.textContent ||
    el.getAttribute('placeholder') ||
    el.getAttribute('title') ||
    el.textContent ||
    '';
  // Credential-shaped fields never contribute a value (or a name from one):
  // password type (skipped below), -webkit-text-security masking, or a
  // sensitive autocomplete token (password, one-time-code, cc-*).
  const sensitive = (el) => {
    const cs = getComputedStyle(el);
    if (cs.webkitTextSecurity && cs.webkitTextSecurity !== 'none') return true;
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    return ac.includes('password') || ac.includes('one-time-code') || ac.startsWith('cc-');
  };
  const roleOf = (el) => {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === 'button') return 'button';
    if (tag === 'a') return 'link';
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (t === 'button' || t === 'submit' || t === 'reset' || t === 'image') return 'button';
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (t === 'search') return 'searchbox';
      return 'textbox';
    }
    return '';
  };
  const selector = 'a[href], button, input, select, textarea, [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="textbox"], [role="searchbox"], [role="combobox"], [tabindex]';
  const out = [];
  for (const el of document.querySelectorAll(selector)) {
    if (el.tagName.toLowerCase() === 'input' && (el.getAttribute('type') || '').toLowerCase() === 'password') continue;
    const r = visible(el);
    if (!r) continue;
    const role = roleOf(el);
    if (!role) continue;
    const name = nameOf(el).replace(/\\s+/g, ' ').trim().slice(0, 200);
    let value = '';
    if (!sensitive(el) && 'value' in el && el.tagName.toLowerCase() !== 'button') value = String(el.value || '').slice(0, 200);
    if (!name && !value) continue;
    out.push({
      role, name, value,
      disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true',
      x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
    });
    if (out.length >= 300) break;
  }
  return {url: location.href, title: document.title, css_w: window.innerWidth, css_h: window.innerHeight, elements: out};
})()
"""

MAX_PAGE_ELEMENTS = 300
# After a page action the lane waits for network + layout to settle before
# the next frame: poll briefly, cap total (a page that never settles must
# not stall the task; the next screenshot shows whatever is there).
SETTLE_TIMEOUT_S = 2.0
SETTLE_POLL_S = 0.05
_SETTLE_SCRIPT = """
(() => {
  // Completed entries only: duration === 0 is a cached instant load, not
  // in-flight work (counting it stalls every action for the full cap).
  const pending = performance.getEntriesByType('resource')
    .filter((e) => performance.now() - e.startTime < e.duration).length;
  const ready = document.readyState;
  return {ready, pending};
})()
"""


class BrowserLaneError(ValueError):
    """The lane is misconfigured or the browser did not answer as expected."""


def lane_host_port(spec: str) -> tuple[str, int]:
    """`127.0.0.1:9222` (or `localhost:9222`) → (host, port). Loopback only.

    A bare port (`9222`) means 127.0.0.1. Anything else — a DNS name, a
    public IP, a URL with a scheme or path — is refused before connecting.
    """
    text = (spec or "").strip()
    if not text:
        raise BrowserLaneError("browser_lane is empty (use 127.0.0.1:<port> or off)")
    if text.lower() in ("off", "none"):
        raise BrowserLaneError("browser lane is off")
    if ":" not in text:
        host, port_text = "127.0.0.1", text
    else:
        host, _, port_text = text.rpartition(":")
        host = host.strip("[]")
    if not re.fullmatch(r"\d{1,5}", port_text or ""):
        raise BrowserLaneError(f"invalid browser_lane port in {spec!r}")
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise BrowserLaneError(f"invalid browser_lane port in {spec!r}")
    if not _is_loopback(host):
        raise BrowserLaneError(f"browser_lane host {host!r} is not loopback; the DevTools port must stay on this Mac")
    return host, port


def _page_role(role: str) -> str:
    """Page role → the AX-style role the element table and gate already use."""
    known = {
        "button": "AXButton",
        "link": "AXLink",
        "checkbox": "AXCheckBox",
        "radio": "AXRadioButton",
        "textbox": "AXTextField",
        "searchbox": "AXSearchField",
        "combobox": "AXComboBox",
        "menuitem": "AXMenuItem",
        "tab": "AXTab",
        "slider": "AXSlider",
    }
    return known.get(role.strip().lower(), "AXButton")


@dataclass
class PageElements:
    url: str
    title: str
    rows: list[dict]
    target_id: str = ""  # active tab id the rows were listed from (act() re-verifies it)

    def table(self, table_id: str, frame_seq: int, width: int, height: int) -> ElementTable:
        """Rows as an ElementTable in frame pixels. The caller maps page
        coordinates onto the frame first (rows carry page x/y/w/h); this
        builder only numbers, caps and marks them `source: "page"`."""
        out: dict[int, dict] = {}
        for row in self.rows[:MAX_PAGE_ELEMENTS]:
            n = len(out) + 1
            el: dict[str, Any] = {
                "role": _page_role(str(row.get("role") or "")),
                "x": int(row["x"]),
                "y": int(row["y"]),
                "w": int(row["w"]),
                "h": int(row["h"]),
                "source": "page",
            }
            name = str(row.get("name") or "").strip()
            if name:
                el["title"] = name[:200]
            value = str(row.get("value") or "").strip()
            # Secret-shaped values never reach the planner (the page script
            # already skips masked/sensitive-autocomplete fields; this is
            # the brain-side belt to its suspenders). A field merely named
            # like "Email" keeps its ordinary value.
            if value and value != name and not any(SENSITIVE_FIELD.search(r) for r in readings(value)):
                el["value"] = value[:200]
            # CSS-px box + originating tab: act() dispatches in CSS px and
            # re-verifies the tab before touching it.
            for key in ("css_x", "css_y", "css_w_px", "css_h_px"):
                if row.get(key) is not None:
                    el[key] = int(row[key])
            if row.get("target_id"):
                el["target_id"] = str(row["target_id"])
            if row.get("disabled") is True:
                el["enabled"] = False
            out[n] = el
        return ElementTable(table_id, frame_seq, width, height, out)


class DevToolsClient:
    """Minimal CDP client for the lane: HTTP target list + one WS session.

    `http_get` and `ws_connect` are injectable so tests run against fakes
    with no real browser (CONTRIBUTING.md: offline only)."""

    def __init__(
        self,
        host: str,
        port: int,
        *,
        http_get: Callable[..., Awaitable[Any]] | None = None,
        ws_connect: Callable[..., Any] | None = None,
        timeout: float = 5.0,
    ) -> None:
        self.host, self.port = host, port
        self.timeout = timeout
        self._http_get = http_get
        self._ws_connect = ws_connect or connect

    @property
    def http_base(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"

    async def _get_json(self, path: str) -> Any:
        if self._http_get is not None:
            return await self._http_get(f"{self.http_base}{path}")
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            response = await client.get(f"{self.http_base}{path}")
            response.raise_for_status()
            return response.json()

    async def active_target(self) -> dict:
        """The first page target (the tab the user is looking at)."""
        try:
            targets = await self._get_json("/json/list")
        except Exception as exc:
            raise BrowserLaneError(f"cannot list browser tabs at {self.http_base}: {exc}") from exc
        if not isinstance(targets, list):
            raise BrowserLaneError("browser did not return a tab list")
        for target in targets:
            if not (isinstance(target, dict) and target.get("type") == "page" and target.get("webSocketDebuggerUrl")):
                continue
            # Internal pages (extensions, devtools) are not user tabs.
            url = str(target.get("url") or "")
            if url.startswith(("chrome-extension://", "devtools://", "chrome://")):
                continue
            return target
        raise BrowserLaneError("no page tab is open in the debugging browser")

    async def page_elements(self) -> PageElements:
        """Visible interactive elements of the active tab (passwords excluded
        in the page script; see `_PAGE_SCRIPT`)."""
        target = await self.active_target()
        url = await self._session(expect_target=str(target.get("id") or "") or None)
        try:
            async with self._ws_connect(url, open_timeout=self.timeout, close_timeout=2, proxy=None) as ws:
                result = await self._evaluate(ws, _PAGE_SCRIPT)
        except BrowserLaneError:
            raise
        except Exception as exc:
            raise BrowserLaneError(f"DevTools connection failed: {exc}") from exc
        if not isinstance(result, dict) or not isinstance(result.get("elements"), list):
            raise BrowserLaneError("browser returned an unreadable page listing")
        rows = []
        for row in result["elements"]:
            if not isinstance(row, dict):
                continue
            try:
                box = [int(row[k]) for k in ("x", "y", "w", "h")]
            except (KeyError, TypeError, ValueError):
                continue
            if box[2] <= 0 or box[3] <= 0:
                continue
            rows.append(
                {
                    "css_w": result.get("css_w"),
                    "css_h": result.get("css_h"),
                    "role": str(row.get("role") or ""),
                    "name": str(row.get("name") or ""),
                    "value": str(row.get("value") or ""),
                    "disabled": row.get("disabled") is True,
                    "x": box[0],
                    "y": box[1],
                    "w": box[2],
                    "h": box[3],
                }
            )
        return PageElements(
            url=str(result.get("url") or ""),
            title=str(result.get("title") or ""),
            rows=rows[:MAX_PAGE_ELEMENTS],
            target_id=str(target.get("id") or ""),
        )

    # ------------------------------------------------------------ acting
    async def _session(self, expect_target: str | None = None):
        """(ws, url) for the active tab, loopback-checked. Caller closes.

        The debugger URL is parsed, never string-split: userinfo tricks
        (`ws://127.0.0.1:9222@evil.com/…`) must not pass as loopback.
        `expect_target` binds the session to the tab the rows came from."""
        target = await self.active_target()
        if expect_target is not None and str(target.get("id") or "") != expect_target:
            raise BrowserLaneError("the active browser tab changed since the page was listed; refusing to act")
        url = str(target["webSocketDebuggerUrl"])
        parts = urlsplit(url)
        if (
            parts.scheme not in ("ws", "wss")
            or parts.username is not None
            or parts.password is not None
            or not _is_loopback(parts.hostname)
            or parts.port != self.port
        ):
            raise BrowserLaneError("browser returned a non-loopback DevTools URL; refusing to connect")
        return url

    async def _call(self, ws, method: str, params: dict | None = None) -> dict:
        self._next_id = getattr(self, "_next_id", 1) + 1
        call_id = self._next_id
        await ws.send(json.dumps({"id": call_id, "method": method, "params": params or {}}))
        while True:
            raw = await asyncio.wait_for(ws.recv(), timeout=self.timeout)
            try:
                message = json.loads(raw)
            except (ValueError, TypeError) as exc:
                raise BrowserLaneError("browser returned an unreadable reply") from exc
            if not isinstance(message, dict):
                continue
            if message.get("id") != call_id:
                continue  # an event or another reply: keep waiting for ours
            if "error" in message:
                raise BrowserLaneError(f"browser refused {method}: {message['error']}")
            result = message.get("result")
            return result if isinstance(result, dict) else {}

    async def _evaluate(self, ws, expression: str) -> Any:
        result = await self._call(ws, "Runtime.evaluate", {"expression": expression, "returnByValue": True})
        inner = result.get("result") if isinstance(result, dict) else None
        if isinstance(inner, dict) and "value" in inner:
            return inner["value"]
        return None

    async def wait_settled(
        self, ws, timeout: float = SETTLE_TIMEOUT_S, should_stop: Callable[[], bool] | None = None
    ) -> bool:
        """Poll until the page reports no pending resources (cap: timeout).

        True when settled, False on timeout (the next frame still shows the
        page; a never-settling page must not stall the task). A navigation
        destroying the execution context mid-poll ends the wait instead of
        failing the action (the next frame re-lists the new page)."""
        end = time.monotonic() + timeout
        while True:
            if should_stop is not None and should_stop():
                return False
            try:
                state = await self._evaluate(ws, _SETTLE_SCRIPT)
            except BrowserLaneError:
                return False
            if (
                isinstance(state, dict)
                and state.get("ready") in ("complete", "interactive")
                and not state.get("pending")
            ):
                return True
            if time.monotonic() >= end:
                return False
            await asyncio.sleep(SETTLE_POLL_S)

    async def act(
        self,
        action: str,
        row: dict,
        *,
        text: str | None = None,
        should_stop: Callable[[], bool] | None = None,
    ) -> dict:
        """One gated page action at a row's centre, then settle.

        action: "press" (click), "focus", or "type" (with `text`). Returns
        {"settled": bool}. Raises BrowserLaneError on any browser refusal;
        the caller maps that to a command error the planner can read.
        `should_stop` (Esc twice / kill switch) is checked between input
        events: a stopped action sends nothing further."""
        if action not in ("press", "focus", "type"):
            raise BrowserLaneError(f"unknown page action {action!r}")
        if row.get("disabled") is True:
            raise BrowserLaneError("that page element is disabled")
        # CDP input takes CSS viewport px. Rows mapped for the frame carry
        # css_x/css_y/css_w_px/css_h_px alongside frame x/y/w/h; unmapped
        # rows (tests, direct callers) are already CSS px.
        css_x = int(row.get("css_x", row["x"]))
        css_y = int(row.get("css_y", row["y"]))
        css_w = int(row.get("css_w_px", row["w"]))
        css_h = int(row.get("css_h_px", row["h"]))
        x = css_x + css_w // 2
        y = css_y + css_h // 2
        expect = str(row.get("target_id") or "") or None
        url = await self._session(expect_target=expect)
        try:
            async with self._ws_connect(url, open_timeout=self.timeout, close_timeout=2, proxy=None) as ws:
                # No domain enables: Runtime.evaluate and Input.dispatch*
                # need none, and there is no Input.enable in CDP (it would
                # fail every action on a real Chromium).
                if action == "type":
                    # Click to focus, then keyboard input (insertText handles
                    # any text without per-key events); passwords never
                    # appear as rows, so this cannot type into one by id.
                    await self._mouse(ws, "mouseMoved", x, y)
                    await self._mouse(ws, "mousePressed", x, y)
                    await self._mouse(ws, "mouseReleased", x, y)
                    if should_stop is not None and should_stop():
                        raise BrowserLaneError("stopped")
                    await self._call(ws, "Input.insertText", {"text": text or ""})
                elif action == "focus":
                    await self._mouse(ws, "mouseMoved", x, y)
                    if should_stop is not None and should_stop():
                        raise BrowserLaneError("stopped")
                    await self._mouse(ws, "mousePressed", x, y)
                    await self._mouse(ws, "mouseReleased", x, y)
                else:  # press: a full click (down + up, like a user click)
                    await self._mouse(ws, "mouseMoved", x, y)
                    if should_stop is not None and should_stop():
                        raise BrowserLaneError("stopped")
                    await self._mouse(ws, "mousePressed", x, y)
                    await self._mouse(ws, "mouseReleased", x, y)
                settled = await self.wait_settled(ws, should_stop=should_stop)
                return {"settled": settled}
        except BrowserLaneError:
            raise
        except Exception as exc:
            raise BrowserLaneError(f"DevTools connection failed: {exc}") from exc

    async def _mouse(self, ws, kind: str, x: int, y: int) -> None:
        button = "none" if kind == "mouseMoved" else "left"
        params: dict[str, Any] = {"type": kind, "x": x, "y": y, "button": button, "clickCount": 1}
        if kind != "mouseMoved":
            params["buttons"] = 1 if kind == "mousePressed" else 0
        await self._call(ws, "Input.dispatchMouseEvent", params)


def get_client(spec: str, cfg: Any = None) -> DevToolsClient | None:
    """None when the lane is off (default): nothing connects anywhere."""
    text = (spec or "").strip()
    if not text or text.lower() in ("off", "none"):
        return None
    host, port = lane_host_port(text)
    return DevToolsClient(host, port)
