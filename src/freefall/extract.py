"""Data read off the screen: `data csv|json|markdown "..."` (#129).

The planner writes what it reads as one line with a format tag. The brain
checks the shape (CSV rows with the same number of columns, JSON that
parses, a Markdown table or list), merges what later lines add (after a
scroll, or a long table written in parts: rows already there are dropped,
the header is kept once) and renders the result again, so what the user
copies or saves is well formed. Nothing here posts input.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from typing import Any

FORMATS = ("csv", "json", "markdown")
FORMAT_ALIASES = {"md": "markdown"}
MAX_DATA_CHARS = 8_000  # one data line
MAX_RESULT_CHARS = 60_000  # everything merged in one task
MAX_ROWS = 2_000

_LIST_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*\S)\s*$")
_SEPARATOR_CELL = re.compile(r"^\s*:?-{3,}:?\s*$")


class DataError(ValueError):
    """The text does not have the shape its format tag promises."""


@dataclass
class Data:
    """The data of one task, merged from its data lines.

    csv and Markdown tables: rows[0] is the header. Markdown lists: one cell
    per row (table False). json: value is the parsed document.
    """

    format: str
    rows: list[list[str]] = field(default_factory=list)
    value: Any = None
    table: bool = True

    @property
    def count(self) -> int:
        """Data rows (the header not counted), list items or JSON items."""
        if self.format == "json":
            return len(self.value) if isinstance(self.value, list) else 1
        return max(0, len(self.rows) - (1 if self.table else 0))

    def body(self) -> list:
        """The rows or items a later line is lined up against."""
        if self.format == "json":
            return self.value if isinstance(self.value, list) else [self.value]
        return self.rows[1:] if self.table else self.rows

    def render(self) -> str:
        if self.format == "json":
            return json.dumps(self.value, ensure_ascii=False, indent=2)
        if self.format == "csv":
            buf = io.StringIO()
            csv.writer(buf, lineterminator="\n").writerows(self.rows)
            return buf.getvalue().rstrip("\n")
        if not self.table:
            return "\n".join(f"- {r[0]}" for r in self.rows)

        def row(cells: list[str]) -> str:
            return "| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |"

        head = self.rows[0]
        return "\n".join([row(head), "|" + "|".join("---" for _ in head) + "|"] + [row(r) for r in self.rows[1:]])


def normalize_format(name: str) -> str | None:
    name = FORMAT_ALIASES.get(name.lower(), name.lower())
    return name if name in FORMATS else None


def _same_width(rows: list[list[str]], what: str) -> None:
    width = len(rows[0])
    for i, r in enumerate(rows[1:], 2):
        if len(r) != width:
            raise DataError(f"{what} row {i} has {len(r)} columns, the first row has {width}")


def _csv(text: str) -> Data:
    try:
        rows = [r for r in csv.reader(io.StringIO(text.strip("\n")), strict=True) if any(c.strip() for c in r)]
    except csv.Error as exc:
        raise DataError(f"CSV does not parse: {exc}") from None
    if not rows:
        raise DataError("CSV has no rows")
    rows = [[c.strip() for c in r] for r in rows]
    _same_width(rows, "CSV")
    return Data("csv", rows)


def _cells(line: str) -> list[str]:
    s = line.strip()
    s = s[1:] if s.startswith("|") else s
    s = s[:-1] if s.endswith("|") and not s.endswith("\\|") else s
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", s)]


def _markdown(text: str) -> Data:
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    if lines[0].lstrip().startswith("|"):
        if len(lines) < 2 or not all(_SEPARATOR_CELL.match(c) for c in _cells(lines[1])):
            raise DataError("a Markdown table needs a header row, then a |---| separator row")
        if any(not ln.lstrip().startswith("|") for ln in lines):
            raise DataError("every Markdown table row starts with |")
        rows = [_cells(lines[0])] + [_cells(ln) for ln in lines[2:]]
        _same_width(rows, "Markdown table")
        return Data("markdown", rows)
    items = []
    for ln in lines:
        m = _LIST_ITEM.match(ln)
        if not m:
            raise DataError(f"not a Markdown table row or list item: {ln.strip()[:60]!r}")
        items.append([m.group(1)])
    return Data("markdown", items, table=False)


def _json(text: str) -> Data:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DataError(f"JSON does not parse: {exc.msg} at line {exc.lineno} column {exc.colno}") from None
    if not isinstance(value, (list, dict)):
        raise DataError("JSON must be an array or an object")
    return Data("json", value=value)


def parse(fmt: str, text: str) -> Data:
    """Check text against its format tag; DataError says what is wrong."""
    if not text.strip():
        raise DataError("data is empty")
    data = {"csv": _csv, "markdown": _markdown, "json": _json}[fmt](text)
    _check_size(data)
    return data


def _key(item: Any) -> str:
    return json.dumps(item, sort_keys=True, ensure_ascii=False)


def merge(old: Data | None, new: Data) -> tuple[Data, int]:
    """Add the rows of new to old. Returns the merged data and how many rows
    (or JSON items) were new.

    Identical rows are real data and are all kept. Only the overlap between
    two lines is dropped: after a scroll, the longest run at the end of old
    that the new line starts with is the part that was already copied."""
    if old is None:
        if new.format == "json" and not isinstance(new.value, list):
            return new, 1
        old = Data(new.format, new.rows[:1] if new.format != "json" and new.table else [], table=new.table)
        if new.format == "json":
            old.value = []
    elif new.format != old.format:
        raise DataError(f"this task's data is {old.format}; keep that format")
    elif new.format == "json":
        if not (isinstance(old.value, list) and isinstance(new.value, list)):
            raise DataError("only a JSON array can be continued; write the whole document again as one array")
    elif new.table != old.table:
        raise DataError(f"this task's data is a Markdown {'table' if old.table else 'list'}; keep that shape")
    elif new.table and new.rows[0] != old.rows[0]:
        raise DataError("the header changed; continue under the same header as before")
    have = [_key(r) for r in old.body()]
    incoming = new.body()
    keys = [_key(r) for r in incoming]
    overlap = next((k for k in range(min(len(have), len(keys)), 0, -1) if have[len(have) - k :] == keys[:k]), 0)
    added = incoming[overlap:]
    if new.format == "json":
        merged = Data("json", value=old.value + added)
    else:
        merged = Data(old.format, old.rows + added, table=old.table)
    _check_size(merged)
    return merged, len(added)


def _check_size(data: Data) -> None:
    if data.count > MAX_ROWS:
        raise DataError(f"more than {MAX_ROWS} rows")
    if len(data.render()) > MAX_RESULT_CHARS:
        raise DataError(f"more than {MAX_RESULT_CHARS} characters")
