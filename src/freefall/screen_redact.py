"""Labels for private values in the accessibility text a model gets (off by default).

With `redact_screen = "on"`, emails, phone numbers, card numbers, IBANs and
key shapes in the element table are replaced by labels such as `[EMAIL_1]`
before the planner prompt and the decider's app state are built. The label
map stays in this process. When the planner writes `type "[EMAIL_1]"`, the
value is put back just before the line goes to the executor, so the model can
enter an address it never read.

Only text is covered. The screenshot still shows every value. Names, postal
addresses, one-time codes and free text are not detected, and neither is a
key with no known prefix and too few digits to look random (the AWS secret
key shape). What the user says or types in the task is sent as is. This
reduces what leaves the computer; it does not guarantee anything.
"""

from __future__ import annotations

import re
from dataclasses import replace

from . import redact as _keys
from .commands import Command, quote
from .elements import TEXT_KEYS, ElementTable

# What `type "[X_1]"` may put back without the user: contact details. A card
# number, IBAN or key typed on the model's say-so is how a page that fooled
# the model would move one, so those are always refused.
RESTORABLE = ("EMAIL", "PHONE")
LABEL = re.compile(r"\[(EMAIL|PHONE|CARD|IBAN|KEY)_(\d+)\]")

_EMAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+\-]*@[A-Za-z0-9][A-Za-z0-9\-]*(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_CARD = re.compile(r"(?<![\w.\-])\d(?:[ \-]?\d){12,18}(?![\w\-]|\.\d)")
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?![A-Za-z0-9])")
_IBAN_LEN = {"AT": 20, "BE": 16, "CH": 21, "DE": 22, "DK": 18, "ES": 24, "FI": 18, "FR": 27, "GB": 22, "IE": 22, "IT": 27,
             "LU": 20, "NL": 18, "NO": 15, "PL": 28, "PT": 25, "SE": 24}  # fmt: skip
_IBAN_COUNTRIES = frozenset(
    "AD AE AL AT AZ BA BE BG BH BR BY CH CR CY CZ DE DK DO EE EG ES FI FO FR GB GE GI GL GR GT HR HU IE IL IQ IS IT JO "
    "KW KZ LB LC LI LT LU LV MC MD ME MK MR MT MU NL NO PK PL PS PT QA RO RS SA SC SE SI SK SM ST SV TL TN TR UA VA VG XK".split()
)
_PHONE = re.compile(
    r"(?<![\w.,/#\-])(?:\+\d{1,3}[ .\-]?)?(?:\(\d{2,4}\)[ .\-]?)?\d{1,4}(?:[ .\-]\d{2,4}){1,5}(?![\w\-]|[.,]\d)"
)
_DATE = re.compile(r"^\d{4}[.\-]\d{2}[.\-]\d{2}$|^\d{2}[.\-]\d{2}[.\-]\d{4}$")
_PHONE_WORD = re.compile(r"\b(?:tel|phone|mobile|cell|call|fax|whatsapp|dial)\b[^\n]{0,24}$", re.I)
# Key prefixes redact._PATTERNS does not list yet (open PR #261 adds most of
# them there; then this list can shrink). Every pattern in redact._PATTERNS
# is used as well, so a shape added for logs is covered here too.
_MORE_KEYS = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|whsec_[A-Za-z0-9]{16,}"
    r"|glpat-[A-Za-z0-9_\-]{16,}|[rs]k_(?:live|test)_[A-Za-z0-9]{16,})"
)


def luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total, alt = total + d, not alt
    return total % 10 == 0


def iban_ok(compact: str) -> bool:
    """ISO 13616 mod-97 check."""
    s = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in s)) % 97 == 1


def _phone(text: str, m: re.Match[str]) -> bool:
    s = m.group(0)
    digits = re.sub(r"\D", "", s)
    if not 7 <= len(digits) <= 15 or _DATE.match(s):
        return False
    parts = re.split(r"[ .\-]", s)
    if "." in s and len(parts) == 4 and all(p.isdigit() and int(p) < 256 for p in parts):
        return False  # an IP address
    if s.startswith("+") or "(" in s:
        return True
    if re.search(r"\d{3}[ .\-]\d{4}$", s) and len(digits) in (7, 10, 11):
        return True
    return bool(_PHONE_WORD.search(text[max(0, m.start() - 32) : m.start()]))


def _iban_end(m: re.Match[str]) -> int | None:
    """Where the IBAN that starts at `m` ends, or None when it is not one."""
    run = m.group(0)
    country = run[:2]
    if country not in _IBAN_COUNTRIES:
        return None
    want = _IBAN_LEN.get(country)
    compact, end = "", 0
    for i, ch in enumerate(run):
        if ch != " ":
            compact += ch
            end = i + 1
            if want and len(compact) == want:
                break
    if not 15 <= len(compact) <= 34 or (want and len(compact) < want):
        return None
    # A wrong checksum is still covered: a typo'd or test IBAN reads as one.
    return m.start() + end if iban_ok(compact) or sum(c.isdigit() for c in compact) >= 8 else None


def find(text: str) -> list[tuple[str, int, int]]:
    """(kind, start, end) of each private value in `text`, left to right,
    never overlapping. The first detector to claim a span keeps it."""
    hits: list[tuple[str, int, int]] = []

    def add(kind: str, start: int, end: int) -> None:
        if start < end and not any(start < e and s < end for _, s, e in hits):
            hits.append((kind, start, end))

    for m in _EMAIL.finditer(text):
        add("EMAIL", m.start(), m.end())
    for pattern, _ in _keys._PATTERNS:
        for m in pattern.finditer(text):
            # A pattern with a group keeps its first group (`Bearer `, `?key=`)
            # and scrubs the rest: only the rest is the value.
            start = m.end(1) if pattern.groups else m.start()
            while start < m.end() and text[start].isspace():
                start += 1
            add("KEY", start, m.end())
    for m in _MORE_KEYS.finditer(text):
        add("KEY", m.start(), m.end())
    for m in _IBAN.finditer(text):
        if (end := _iban_end(m)) is not None:
            add("IBAN", m.start(), end)
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and luhn(digits):
            add("CARD", m.start(), m.end())
    for m in _keys._KEYISH_RUN.finditer(text):
        if _keys._scrub_keyish(m) != m.group(0):
            add("KEY", m.start(), m.end())
    for m in _PHONE.finditer(text):
        if _phone(text, m):
            add("PHONE", m.start(), m.end())
    return sorted(hits, key=lambda h: h[1])


def _same(kind: str, value: str) -> str:
    """What makes two readings the same value: digits for a card or phone
    ("4242 4242 ..." is "4242-4242-..."), no spaces and no case for an IBAN or
    an email. A near match is another value (jan@ is not jon@)."""
    if kind in ("CARD", "PHONE"):
        return kind + ":" + re.sub(r"\D", "", value)
    if kind in ("IBAN", "EMAIL"):
        return kind + ":" + re.sub(r"\s", "", value).casefold()
    return kind + ":" + value


class Vault:
    """value <-> label for one run, in memory only. One label per value,
    whichever text it was read from and in whatever order: the planner, the
    decider and a later turn must all see the same value as the same label."""

    def __init__(self) -> None:
        self._labels: dict[str, str] = {}
        self._values: dict[str, str] = {}
        self._counts: dict[str, int] = {}

    def label(self, kind: str, value: str) -> str:
        key = _same(kind, value)
        if (got := self._labels.get(key)) is None:
            self._counts[kind] = n = self._counts.get(kind, 0) + 1
            got = self._labels[key] = f"[{kind}_{n}]"
            self._values[got] = value
        return got

    def value(self, label: str) -> str | None:
        return self._values.get(label)

    def __len__(self) -> int:
        return len(self._values)


class ScreenRedactor:
    def __init__(self) -> None:
        self.vault = Vault()

    def text(self, text: str) -> str:
        """`text` with each private value replaced by its label."""
        out, at = [], 0
        for kind, start, end in find(text):
            out += [text[at:start], self.vault.label(kind, text[start:end])]
            at = end
        return "".join(out) + text[at:]

    def table(self, table: ElementTable) -> ElementTable:
        """A copy of `table` with labels in every text field. The whole text is
        redacted before the prompt's 60 character cut, so no half of a value is
        left at the end of a line. `table` itself is unchanged: the safety gate
        and the client keep the real one."""
        covered = {
            n: {**el, **{k: self.text(el[k]) for k in TEXT_KEYS if isinstance(el.get(k), str)}}
            for n, el in table.elements.items()
        }
        return replace(table, elements=covered)

    def hint(self) -> str | None:
        """A line for the planner once any value has a label."""
        if not len(self.vault):
            return None
        return (
            "Private values in the element list are replaced by labels such as [EMAIL_1]. To enter an email or "
            'phone number, write its label: type "[EMAIL_1]". Card numbers, IBANs and keys cannot be entered '
            "this way: ask the user."
        )

    def restore(self, cmd: Command) -> tuple[Command, str | None]:
        """`cmd` with labels in typed text replaced by their values, for the
        executor only. (cmd, error) when a label is unknown or may not be typed."""
        text = cmd.args.get("text")
        if cmd.verb not in ("type", "el_type") or not isinstance(text, str):
            return cmd, None
        labels = {m.group(0): m.group(1) for m in LABEL.finditer(text)}
        if not labels:
            return cmd, None
        for label, kind in labels.items():
            if self.vault.value(label) is None:
                return cmd, f"{label} is not a value from this screen"
            if kind not in RESTORABLE:
                return cmd, f"{label} may not be typed by the agent: ask the user to enter it"
        raw = cmd.raw
        for label in labels:
            value = self.vault.value(label) or ""
            text = text.replace(label, value)
            raw = raw.replace(label, quote(value)[1:-1])
        return replace(cmd, args={**cmd.args, "text": text}, raw=raw), None


def make(mode: str) -> ScreenRedactor | None:
    """The redactor for `redact_screen`: None when off."""
    return ScreenRedactor() if mode == "on" else None
