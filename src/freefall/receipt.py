"""Build a standalone receipt without copying free-form log fields by default."""

from __future__ import annotations

import os
from collections.abc import Iterable
from html import escape
from pathlib import Path

from .clock import CLOCKS
from .commands import VERBS
from .redact import redact

_STATUSES = ("done", "asked", "unverified", "max_turns", "timeout", "stopped", "stuck", "error")
_MODES = ("drive", "guide", "background", "private", "dry-run", "live")
_STYLE = """
body{font:16px/1.55 system-ui;color:#182338;background:#f4f6fa;margin:4% auto;padding:0 4%;max-width:1100px}
header{border-top:5px solid #285ac8}h1{letter-spacing:-.04em;margin-bottom:0}p,small{color:#465873}
section{background:white;border:1px solid #dae1eb;border-radius:12px;margin:2em 0;padding:1.25em}
h2{margin:0;font-size:1.25em}strong{color:#214bb0}div{overflow:auto}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:.65em;border-bottom:1px solid #e1e7ef}
th{color:#495974;background:#f4f6fa}td:last-child{text-align:right}
code{white-space:pre-wrap;overflow-wrap:anywhere}details{margin-top:1em}summary{cursor:pointer}
@media print{body{background:white;margin:0}div{overflow:visible}tr{break-inside:avoid}}
"""


def _number(value: object) -> str:
    # JSON can also decode booleans, infinities and huge numbers.
    if type(value) in (int, float) and 0 <= value < 10**12:
        return str(value) if isinstance(value, int) else f"{value:.1f}"
    return "—"


def _table(headings: tuple[str, ...], rows: list[str]) -> str:
    head = "".join(f'<th scope="col">{label}</th>' for label in headings)
    return f"<div><table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"


def _task(
    index: int, mode: str, events: list[dict], status: str, include_commands: bool, verified_p: object = None
) -> str:
    actions, timings = [], []
    for i, event in enumerate(events, 1):
        command = event.get("command")
        command = command if isinstance(command, str) else ""
        words = command.split(maxsplit=1)
        verb = words[0] if words else ""
        label = verb if verb in VERBS else "unknown"
        if include_commands and command:
            label = escape(redact(command))
        extra = event.get("extra")
        extra = extra if isinstance(extra, dict) else {}
        verdict = extra.get("verdict")
        if verdict not in ("allow", "deny", "confirm"):
            verdict = "—"
        result = "—"
        if extra.get("skipped"):
            result = "Skipped"
        elif extra.get("error"):
            result = "Error"
        elif verdict == "deny":
            result = "Denied"
        elif verdict in ("allow", "confirm") and _number(event.get("dispatched_t")) != "—" and mode != "Mode unknown":
            result = "Simulated" if mode == "dry-run" else "Dispatched"
        clocks = event.get("clocks")
        clocks = clocks if isinstance(clocks, dict) else {}
        actions.append(
            f"<tr><td>{i}</td><td>{_number(event.get('turn'))}</td><td><code>{label}</code></td>"
            f"<td>{verdict}</td><td>{result}</td><td>{_number(clocks.get('total'))}</td></tr>"
        )
        cells = "".join(f"<td>{_number(clocks.get(key))}</td>" for key in CLOCKS)
        timings.append(f"<tr><td>{i}</td>{cells}</tr>")
    title = (
        f"<section><h2>Task {index} · <strong>{status}</strong></h2><p>{mode} · {len(actions)} recorded commands</p>"
    )
    if type(verified_p) in (int, float) and 0 <= verified_p <= 1:
        title += f"<p>Recorded completion check score: {verified_p:.2f}</p>"
    if not actions:
        return title + "<p>No command timings recorded.</p></section>"
    main = _table(("#", "Turn", "Command", "Gate", "Result", "Frame to dispatch (ms)"), actions)
    detail = _table(("#", *CLOCKS), timings)
    return title + main + f"<details><summary>Six clocks (ms)</summary>{detail}</details></section>"


def render_receipt(records: Iterable[dict], *, include_commands: bool = False) -> str:
    """A session may contain several tasks, including a last one without run_done."""
    sections = []
    events: list[dict] = []
    mode = default_mode = "Mode unknown"
    pending = False
    for event in records:
        kind = event["type"]
        if kind in ("session", "task_start") and pending:
            sections.append(_task(len(sections) + 1, mode, events, "Incomplete", include_commands))
            events = []
            pending = False
        if kind == "session":
            live = event.get("live")
            default_mode = "live" if live is True else "dry-run" if live is False else "Mode unknown"
            mode = default_mode
        elif kind == "task_start":
            mode = event.get("mode") if event.get("mode") in _MODES else default_mode
            pending = True
        elif kind in ("turn", "timing"):
            pending = True
            if kind == "timing":
                events.append(event)
        elif kind == "run_done":
            status = event.get("status")
            if status not in _STATUSES:
                status = "Unknown"
            sections.append(_task(len(sections) + 1, mode, events, status, include_commands, event.get("verified_p")))
            events = []
            mode = default_mode
            pending = False
    if pending:
        sections.append(_task(len(sections) + 1, mode, events, "Incomplete", include_commands))
    if not sections:
        raise ValueError("no task records in this log")
    notice = "Includes command text. Review before sharing." if include_commands else "Command arguments hidden."
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Freefall run receipt</title><style>{_STYLE}</style></head>
<body><header><h1>Freefall run receipt</h1><p>Tasks recorded · {len(sections)} · {notice}</p></header>
<small>Gate shows the recorded decision. Confirm does not establish approval.
Dispatch does not verify an app change. A dash means unavailable.</small>
{"".join(sections)}</body></html>"""


def save_receipt(path: Path, html: str) -> None:
    """Never overwrite the source log or a previous export."""
    with open(
        path, "x", encoding="utf-8", errors="backslashreplace", opener=lambda name, flags: os.open(name, flags, 0o600)
    ) as out:
        out.write(html)
