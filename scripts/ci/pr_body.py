#!/usr/bin/env python3
"""The pull request description check (the pr-body job). Stdlib only.

    python3 scripts/ci/pr_body.py [EVENT_JSON]   the pull_request event; default $GITHUB_EVENT_PATH

A pull request from outside says what it changes and why, and how it was
tested (CONTRIBUTING.md, "How we review contributions"). Freefall acts on
people's screens, so how a change was tested is what a reviewer reads first.
The template's headings count, and so do the ones people and agents often
write instead ("Summary", "Test plan", "Verification"). Text before the first
heading counts as "What and why". Drafts, bots and the maintainers' own pull
requests are exempt.

Exit code 0 when the description passes or the check does not apply, 1 with
the empty parts named otherwise. The same text goes to the job summary.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

WHAT = "What and why"
TESTED = "How it was tested"
PARTS = (WHAT, TESTED)

# Fewer letters than this is not an answer yet ("make ci passes" has 12).
MIN_LETTERS = 12
# Long enough, but still no answer.
PLACEHOLDERS = frozenset(
    {
        "not applicable",
        "nothing to test",
        "same as above",
        "see above",
        "see below",
        "see description",
        "see the description",
        "see commits",
        "see commit message",
        "see the commit message",
        "self explanatory",
        "self-explanatory",
    }
)
EXEMPT_ASSOCIATIONS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# A heading belongs to a part by its words. Testing words win, so "What was tested" is testing;
# "Checklist" is neither (the template's own checklist is not an answer).
TESTED_WORDS = re.compile(
    r"\b(test\w*|verif\w*|validat\w*|checks?|checked|evidence|proof|repro\w*|qa|ran|results?|measurements?"
    r"|benchmarks?|screenshots?|videos?|demo)\b"
    r"|测试|验证|測試|驗證|テスト|検証",  # no word boundaries in Chinese and Japanese
    re.I,
)
WHAT_WORDS = re.compile(
    r"\b(what|why|summary|changes?|changed|problem|fix(es)?|description|motivation|context|root cause|purpose|overview)\b",
    re.I,
)
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
# A code block opens with 3+ backticks or tildes and closes with a run of the same
# character at least as long and nothing after it (CommonMark), so a ``` line
# inside a ```` block is text.
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
COMMENT = re.compile(r"<!--.*?(-->|\Z)", re.S)


def part_of(heading: str) -> str | None:
    if TESTED_WORDS.search(heading):
        return TESTED
    if WHAT_WORDS.search(heading):
        return WHAT
    return None


def parts(body: str | None) -> dict[str, str]:
    """The text under each part's headings (HTML comments removed), joined when a part has several."""
    text = COMMENT.sub("", body or "").replace("\r\n", "\n")
    found: dict[str, list[str]] = {p: [] for p in PARTS}
    current: str | None = WHAT  # text before the first heading says what and why
    level = 6  # ... and any heading ends it
    fence = ""  # the run that opened the code block we are in
    for line in text.split("\n"):
        f = FENCE.match(line)
        if not fence:
            if f and not (f.group(1)[0] == "`" and "`" in f.group(2)):  # a backtick fence's info has no backticks
                fence = f.group(1)
        elif f and f.group(1)[0] == fence[0] and len(f.group(1)) >= len(fence) and not f.group(2).strip():
            fence = ""
        heading = None if fence or f else HEADING.match(line)
        if heading:
            depth = len(heading.group(1))
            part = part_of(heading.group(2))
            if part is not None:
                current, level = part, depth
                continue
            if current is None or depth <= level:
                current, level = None, depth  # a heading of no part ends the one before
                continue
        if current is not None:
            found[current].append(line)
    return {p: "\n".join(lines).strip() for p, lines in found.items()}


def filled(text: str) -> bool:
    letters = sum(1 for c in text if c.isalpha())
    plain = re.sub(r"[\s*_`>#\[\]().:!-]+", " ", text).strip().lower()
    return letters >= MIN_LETTERS and plain not in PLACEHOLDERS


def missing(body: str | None) -> list[str]:
    """The parts with no real answer, in the template's order."""
    got = parts(body)
    return [p for p in PARTS if not filled(got[p])]


def exempt(draft: bool, login: str, is_bot: bool, association: str) -> str:
    """Why the check does not apply to this pull request, or ''."""
    if draft:
        return "a draft"
    if is_bot or login.endswith("[bot]"):
        return "a bot"
    if association in EXEMPT_ASSOCIATIONS:
        return f"from a maintainer ({association})"
    return ""


def message(empty: list[str]) -> str:
    named = " and ".join(f'"{p}"' for p in empty)
    return (
        f"The description is missing {named}.\n\n"
        'Fill in the template\'s "What and why" and "How it was tested" ("Summary" and "Test plan" '
        "headings work too). For anything a user sees or does, add a screenshot, a short video or the "
        "exact steps. This check runs again when the description changes. "
        'See CONTRIBUTING.md, "How we review contributions".'
    )


def summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"## pr-body\n\n{text}\n")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    path = args[0] if args else os.environ.get("GITHUB_EVENT_PATH", "")
    if not path:
        print("pr-body: no event file (pass one, or run in GitHub Actions)")
        return 2
    event = json.loads(Path(path).read_text(encoding="utf-8"))
    pr = event.get("pull_request") or {}
    user = pr.get("user") or {}
    why = exempt(
        bool(pr.get("draft")),
        str(user.get("login", "")),
        user.get("type") == "Bot",
        str(pr.get("author_association", "")),
    )
    if why:
        print(f"pr-body: skipped, {why}")
        return 0
    empty = missing(pr.get("body"))
    if not empty:
        print("pr-body: ok")
        return 0
    text = message(empty)
    print(text)
    summary(text)
    print(f"pr-body: {len(empty)} part(s) empty")
    return 1


if __name__ == "__main__":
    sys.exit(main())
