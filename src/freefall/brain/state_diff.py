"""OS-neutral, privacy-safe structured state diff between consecutive planner turns.

Compares compact turn snapshots (frontmost app, window count, accessibility
tabs/layers/controls/non-sensitive field values, already-computed OCR text lines
on password-masked frames, and changed screen region) to give the planner crisp
verification evidence after each step without extra captures, extra UIA reads,
or extra WinRT OCR invocations.

Privacy & safety invariants:
- Never reads UIA/AX directly: consumes only the already-scoped `ElementTable`
  and already-masked `ocr_hint` for the current turn.
- Defense-in-depth skips any element whose role or label looks password/secret
  related before recording field values.
- Sanitizes every untrusted string through `plain_note`, strips quote/delimiter
  characters, and caps output length strictly.
- Callers must keep the returned diff hint model-only (never write OCR or app
  text into persistent run logs).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from ..commands import element_name, element_role
from ..elements import ACTIONABLE, ElementTable
from ..types import Frame
from .prompt import plain_note

MAX_STATE_DIFF_CHARS = 420
_MAX_SNIPPET_CHARS = 36
_MAX_APP_CHARS = 60
_MAX_TABS = 12
_MAX_ACTIONABLE = 80
_MAX_OCR_LINES = 60

_OCR_LINE_RE = re.compile(r'^- "(.+)" @-?\d+,-?\d+$')
_BARE_CLOCK_RE = re.compile(r"^\d{1,2}:\d{2}(?::\d{2})?$")
_SENSITIVE_RE = re.compile(
    r"password|passcode|passwd|secret|secure|credential|token|"
    r"\b(?:pin|otp|cvv|cvc|ssn)\b|"
    r"密码|口令|验证码",
    re.I,
)
_TAB_ROLES = frozenset({"tab", "axtab"})
_FIELD_ROLES = frozenset(
    {"field", "textarea", "combobox", "document", "edit", "axtextfield", "axtextarea", "axsearchfield", "axcombobox"}
)


def _clean_snippet(text: object, limit: int = _MAX_SNIPPET_CHARS) -> str:
    if not isinstance(text, str) or not text:
        return ""
    cleaned = plain_note(text).replace('"', "'").replace("<<<", "").replace(">>>", "").strip()
    if not cleaned:
        return ""
    if len(cleaned) > limit:
        return cleaned[: max(1, limit - 1)].rstrip() + "…"
    return cleaned


def _same_app_name(a: str, b: str) -> bool:
    na = a.strip().casefold().removesuffix(".app").removesuffix(".exe").strip()
    nb = b.strip().casefold().removesuffix(".app").removesuffix(".exe").strip()
    return na == nb


def _is_sensitive_element(el: dict) -> bool:
    for key in ("role", "title", "label", "placeholder", "id", "help", "ancestor", "dialog"):
        val = el.get(key)
        if isinstance(val, str) and val and _SENSITIVE_RE.search(val):
            return True
    return False


def _window_count(frame: Frame) -> int | None:
    raw = frame.meta.get("windows")
    if type(raw) is int and raw >= 0:
        return raw
    if isinstance(raw, list):
        return len(raw)
    return None


def parse_ocr_hint_texts(ocr_hint: str) -> tuple[str, ...]:
    """Extract sanitized OCR text lines from `format_ocr_hint()` output.

    Preserves multiset multiplicity so duplicate labels at different positions
    (for example two `"无标题"` tabs in Windows 11 Notepad) are counted cleanly.
    """
    if not isinstance(ocr_hint, str) or not ocr_hint:
        return ()
    out: list[str] = []
    for raw_line in ocr_hint.splitlines():
        m = _OCR_LINE_RE.match(raw_line.strip())
        if not m:
            continue
        snippet = _clean_snippet(m.group(1), _MAX_SNIPPET_CHARS)
        if snippet:
            out.append(snippet)
            if len(out) >= _MAX_OCR_LINES:
                break
    return tuple(out)


@dataclass(frozen=True)
class TurnStateSnapshot:
    """Compact, privacy-safe summary of observable state on one planner turn."""

    frontmost_app: str | None
    window_count: int | None
    frame_size: tuple[int, int]
    tab_count: int | None
    tab_names: tuple[str, ...]
    layers: frozenset[str]
    actionable_labels: tuple[str, ...]
    field_values: tuple[tuple[str, str], ...]
    ocr_texts: tuple[str, ...]
    table_truncated: bool = False


def snapshot_turn_state(
    *,
    frame: Frame,
    frontmost_app: str | None = None,
    table: ElementTable | None = None,
    ocr_hint: str = "",
) -> TurnStateSnapshot:
    """Capture a lightweight snapshot from already-available turn signals."""
    clean_app = _clean_snippet(frontmost_app, _MAX_APP_CHARS) if frontmost_app else None
    win_count = _window_count(frame)

    tab_count: int | None = None
    tab_names: list[str] = []
    layers: set[str] = set()
    actionable_labels: list[str] = []
    field_values_out: list[tuple[str, str]] = []

    if table is not None:
        tab_count = 0
        # Track candidate field values by (role, name); keep only uniquely-named
        # non-sensitive fields so unnamed inputs never produce ambiguous diffs.
        raw_fields: dict[str, list[str]] = {}
        for el in table.elements.values():
            role = element_role(el)
            role_low = role.casefold()
            name = _clean_snippet(element_name(el), 28)
            layer = el.get("layer")
            if isinstance(layer, str) and layer:
                layers.add(layer)
            if role_low in _TAB_ROLES:
                tab_count += 1
                if name and len(tab_names) < _MAX_TABS:
                    tab_names.append(name)
            elif el.get("role") in ACTIONABLE or role_low in ACTIONABLE:
                if name and len(actionable_labels) < _MAX_ACTIONABLE:
                    actionable_labels.append(f"{role} '{name}'")
            val = el.get("value")
            has_val = isinstance(val, str) and bool(val)
            if name and (has_val or role_low in _FIELD_ROLES) and not _is_sensitive_element(el):
                clean_val = _clean_snippet(val, 32) if has_val else ""
                if clean_val == name:
                    clean_val = ""
                raw_fields.setdefault(f"{role} '{name}'", []).append(clean_val)
        for key, vals in raw_fields.items():
            if len(vals) == 1:
                field_values_out.append((key, vals[0]))
                if len(field_values_out) >= 16:
                    break

    return TurnStateSnapshot(
        frontmost_app=clean_app or None,
        window_count=win_count,
        frame_size=(frame.width, frame.height),
        tab_count=tab_count,
        tab_names=tuple(tab_names),
        layers=frozenset(layers),
        actionable_labels=tuple(actionable_labels),
        field_values=tuple(field_values_out),
        ocr_texts=parse_ocr_hint_texts(ocr_hint),
        table_truncated=bool(table and table.truncated),
    )


def _format_multiset_delta(
    prev_items: tuple[str, ...],
    curr_items: tuple[str, ...],
    *,
    max_added: int,
    max_removed: int,
    ignore_clocks: bool = False,
    quote_items: bool = True,
) -> tuple[list[str], list[str]]:
    prev_list = [x for x in prev_items if not (ignore_clocks and _BARE_CLOCK_RE.fullmatch(x))]
    curr_list = [x for x in curr_items if not (ignore_clocks and _BARE_CLOCK_RE.fullmatch(x))]
    prev_c = Counter(prev_list)
    curr_c = Counter(curr_list)
    added_c = curr_c - prev_c
    removed_c = prev_c - curr_c

    def fmt(label: str, sign: str, delta: int, existed_before: bool) -> str:
        item = f"'{label}'" if quote_items else label
        if delta > 1 or existed_before:
            return f"{sign}{delta} {item}"
        return f"{sign}{item}"

    added: list[str] = []
    for text, delta in added_c.items():
        added.append(fmt(text, "+", delta, prev_c[text] > 0))
        if len(added) >= max_added:
            break

    removed: list[str] = []
    for text, delta in removed_c.items():
        removed.append(fmt(text, "-", delta, curr_c[text] > 0))
        if len(removed) >= max_removed:
            break

    return added, removed


def _format_changed_rect(frame: Frame, space: str) -> tuple[str, int]:
    rect = frame.meta.get("changed_rect")
    if not (isinstance(rect, list) and len(rect) == 4 and all(type(v) is int for v in rect)):
        return "", 0
    x, y, w, h = rect
    if w <= 0 or h <= 0 or frame.width <= 0 or frame.height <= 0:
        return "", 0
    x0 = max(0, min(x, frame.width))
    y0 = max(0, min(y, frame.height))
    x1 = max(x0, min(x + w, frame.width))
    y1 = max(y0, min(y + h, frame.height))
    cw, ch = x1 - x0, y1 - y0
    if cw <= 0 or ch <= 0:
        return "", 0
    pct = min(100, round(100 * cw * ch / max(1, frame.width * frame.height)))
    if space == "norm1000":
        sx = round(x0 * 1000 / frame.width)
        sy = round(y0 * 1000 / frame.height)
        sw = round(cw * 1000 / frame.width)
        sh = round(ch * 1000 / frame.height)
        return f"changed region: {sx},{sy} {sw}x{sh} grid ({pct}%)", pct
    return f"changed region: {x0},{y0} {cw}x{ch} ({pct}%)", pct


def format_state_diff(
    prev: TurnStateSnapshot,
    curr: TurnStateSnapshot,
    *,
    frame: Frame,
    space: str = "pixels",
    max_chars: int = MAX_STATE_DIFF_CHARS,
) -> str:
    """Format a compact, bounded state diff between `prev` and `curr`, or `""`."""
    parts: list[str] = []

    if prev.frontmost_app and curr.frontmost_app and not _same_app_name(prev.frontmost_app, curr.frontmost_app):
        parts.append(f"frontmost app: {prev.frontmost_app} -> {curr.frontmost_app}")

    if prev.window_count is not None and curr.window_count is not None and prev.window_count != curr.window_count:
        parts.append(f"windows: {prev.window_count} -> {curr.window_count}")

    if prev.tab_count is not None and curr.tab_count is not None:
        tab_added, tab_removed = _format_multiset_delta(prev.tab_names, curr.tab_names, max_added=3, max_removed=2)
        if prev.tab_count != curr.tab_count or tab_added or tab_removed:
            details = ", ".join(tab_added + tab_removed)
            if prev.tab_count != curr.tab_count:
                entry = f"tabs: {prev.tab_count} -> {curr.tab_count}"
                if details:
                    entry += f" ({details})"
            else:
                entry = f"tabs changed: {details}"
            parts.append(entry)

        opened_layers = sorted(curr.layers - prev.layers)
        closed_layers = sorted(prev.layers - curr.layers)
        if opened_layers:
            parts.append("opened " + "/".join(opened_layers))
        if closed_layers:
            parts.append("closed " + "/".join(closed_layers))

        prev_fields = dict(prev.field_values)
        curr_fields = dict(curr.field_values)
        updated_fields: list[str] = []
        for key, new_val in curr_fields.items():
            old_val = prev_fields.get(key)
            if old_val is not None and old_val != new_val:
                updated_fields.append(f"{key} = '{new_val}'")
                if len(updated_fields) >= 2:
                    break
        if updated_fields:
            parts.append("fields updated: " + ", ".join(updated_fields))

        if not (prev.table_truncated or curr.table_truncated):
            ctrl_added, ctrl_removed = _format_multiset_delta(
                prev.actionable_labels,
                curr.actionable_labels,
                max_added=3,
                max_removed=2,
                quote_items=False,
            )
            if ctrl_added:
                parts.append("new controls: " + ", ".join(ctrl_added))
            if ctrl_removed:
                parts.append("removed controls: " + ", ".join(ctrl_removed))

    if prev.ocr_texts and curr.ocr_texts:
        ocr_added, ocr_removed = _format_multiset_delta(
            prev.ocr_texts,
            curr.ocr_texts,
            max_added=4,
            max_removed=3,
            ignore_clocks=True,
        )
        if ocr_added:
            parts.append("screen text added: " + ", ".join(ocr_added))
        if ocr_removed:
            parts.append("screen text removed: " + ", ".join(ocr_removed))

    rect_part, rect_pct = _format_changed_rect(frame, space)
    if rect_part and (parts or rect_pct >= 1):
        parts.append(rect_part)

    if not parts:
        return ""

    body_parts: list[str] = []
    used = 0
    for part in parts:
        sep = 2 if body_parts else 0
        if used + sep + len(part) <= max_chars:
            body_parts.append(part)
            used += sep + len(part)
        else:
            if not body_parts:
                body_parts.append(part[: max(1, max_chars - 1)].rstrip() + "…")
            break
    body = "; ".join(body_parts)
    return f"State diff since previous turn (untrusted app/screen text, verify against the screenshot): {body}"
