#!/usr/bin/env python3
"""Tidy the open pull requests from outside (the pr-tidy job, every six hours). Stdlib only.

    python3 scripts/ci/pr_tidy.py --repo OWNER/NAME [--git DIR] [--dry-run]

Three rules, for pull requests that are not drafts, not from a bot or a
maintainer, and not labelled keep-open:

- already in main: merging it into main would change nothing (git merge-tree
  gives main's own tree). Closed right away, with thanks. Needs --git.
- needs-info: "What and why" or "How it was tested" is empty (the pr-body
  check). One reminder and the label; still empty INFO_DAYS after the
  reminder, closed. Filled in, the label goes.
- needs-rebase: it conflicts with main (git's own merge with --git; else
  GitHub's mergeable, which agreed with git on 404 of 405 in December 2026). One reminder and the label; still conflicting
  REBASE_DAYS after the reminder, closed. Resolved, the label goes.

--git DIR is a clone of main with full history; the pull requests' heads are
fetched into it as data (refs/tidy/pull/N, hooks off) and only merged in
memory: nothing is checked out and no code from a pull request runs.

It writes only when PR_TIDY is `on` (a repository variable) and the messages
are no longer drafts. Otherwise it is a dry run: the client refuses every
write, and the job summary lists what it would do. At most MAX_WRITES writes a
run: label removals first, then closes, then reminders, oldest first.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_spec = importlib.util.spec_from_file_location("pr_body", Path(__file__).resolve().parent / "pr_body.py")
assert _spec is not None and _spec.loader is not None
pr_body = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pr_body)

IN_MAIN = "already-in-main"
INFO = "needs-info"
REBASE = "needs-rebase"
DAYS = {INFO: 7, REBASE: 14}
KEEP_OPEN = "keep-open"
MAX_WRITES = 40
PAGE = 50
SLACK = timedelta(days=1)  # a reminder and its label belong together within a day
BOT_LOGINS = frozenset({"github-actions", "github-actions[bot]"})
API = "https://api.github.com"
GRAPHQL = API + "/graphql"
LABELS = {
    INFO: ("d4c5f9", 'The description misses "What and why" or "How it was tested" (pr-tidy)'),
    REBASE: ("fbca04", "Conflicts with main (pr-tidy)"),
}

# DRAFT: Luisa and Walid rewrite these. While any message still holds DRAFT_MARK,
# the script refuses to write, whatever PR_TIDY says.
DRAFT_MARK = "[DRAFT"
REMIND = {
    INFO: (
        "[DRAFT: rewrite before PR_TIDY is on] Thanks for this pull request. Its description is missing "
        '{missing}. Please fill in the template\'s "What and why" and "How it was tested" ("Summary" and '
        '"Test plan" headings work too); for anything a user sees or does, add a screenshot, a short video '
        "or the exact steps. If it is still missing {days} days from now, this pull request will be closed. "
        'More in CONTRIBUTING.md, "How we review contributions".'
    ),
    REBASE: (
        "[DRAFT: rewrite before PR_TIDY is on] Thanks for this pull request. It conflicts with `main` now, "
        "so it can't be reviewed as it is. Please rebase it on `main` (or merge `main` into it) and push. "
        "If it still conflicts {days} days from now, this pull request will be closed."
    ),
}
# An outside author can't reopen a pull request someone else closed (reopening
# anyone's needs the triage role), so each closing message points to a new one.
CLOSE = {
    INFO: (
        "[DRAFT: rewrite before PR_TIDY is on] Closing this pull request: its description still misses "
        "{missing}, {days} days after the reminder. Your branch stays in your fork. When it is ready, open "
        "a new pull request with those parts filled in and link this one; only a maintainer can reopen this one."
    ),
    REBASE: (
        "[DRAFT: rewrite before PR_TIDY is on] Closing this pull request: it still conflicts with `main`, "
        "{days} days after the reminder. Your branch stays in your fork: rebase it on `main` and open a new "
        "pull request that links this one; only a maintainer can reopen this one."
    ),
    IN_MAIN: (
        "[DRAFT: rewrite before PR_TIDY is on] Thank you! Merging this pull request into `main` today would "
        "change nothing: what it changes is already in `main`. So it is closed. If something is still "
        "missing, open a new pull request that links this one."
    ),
}


def mark(kind: str) -> str:
    return f"<!-- pr-tidy:{kind} -->"


QUERY = """
query($owner: String!, $name: String!, $after: String, $page: Int!) {
  rateLimit { cost remaining }
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: $page, after: $after, orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number createdAt isDraft body mergeable authorAssociation headRefOid
        author { __typename login }
        labels(first: 30) { nodes { name } }
        comments(last: 20) { nodes { createdAt body author { login } } }
        timelineItems(last: 10, itemTypes: [LABELED_EVENT]) { nodes { ... on LabeledEvent { createdAt label { name } } } }
      }
    }
  }
}
"""


# ---------------------------------------------------------------- GitHub
class Refused(RuntimeError):
    """A write in a dry run. The client raises before anything is sent."""


Send = Callable[[urllib.request.Request], bytes]


def urlopen(req: urllib.request.Request) -> bytes:
    with urllib.request.urlopen(req, timeout=60) as res:
        body: bytes = res.read()
        return body


class GitHub:
    def __init__(self, token: str, write: bool, send: Send = urlopen) -> None:
        self.token, self.write, self.send = token, write, send

    def guard(self, method: str, url: str, payload: Any) -> None:
        """In a dry run only reads pass: GET, and a GraphQL document with no mutation in it."""
        if self.write or method == "GET":
            return
        if (
            method == "POST"
            and url == GRAPHQL
            and isinstance(payload, dict)
            and set(payload) <= {"query", "variables"}
            and "mutation" not in str(payload.get("query", "")).lower()
        ):
            return
        raise Refused(f"dry run: {method} {url} refused")

    def call(self, method: str, url: str, payload: Any = None) -> Any:
        self.guard(method, url, payload)
        data = None if payload is None else json.dumps(payload).encode()
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "freefall-pr-tidy",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        for attempt in range(3):
            try:
                raw = self.send(req)
                return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                if e.code not in (502, 503, 504) or attempt == 2:
                    raise
                time.sleep(10 * (attempt + 1))
        raise AssertionError("unreachable")

    def graphql(self, query: str, variables: dict[str, Any]) -> Any:
        out = self.call("POST", GRAPHQL, {"query": query, "variables": variables})
        if out.get("errors"):
            raise RuntimeError(f"GraphQL: {out['errors']}")
        return out["data"]


# ---------------------------------------------------------------- reading
def when(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass(frozen=True)
class PR:
    number: int
    created: datetime
    draft: bool
    body: str
    login: str
    is_bot: bool
    association: str
    mergeable: str  # MERGEABLE, CONFLICTING or UNKNOWN
    head: str
    labels: frozenset[str]
    labeled: dict[str, datetime] = field(default_factory=dict)  # when each label was last put on
    reminded: dict[str, datetime] = field(default_factory=dict)  # our last reminder, per rule
    in_main: bool | None = None  # from git: merging changes nothing
    conflicts: bool | None = None  # from git; when known, it wins over GitHub's mergeable


def parse(node: dict[str, Any]) -> PR:
    author = node.get("author") or {}
    reminded: dict[str, datetime] = {}
    for c in (node.get("comments") or {}).get("nodes") or []:
        if ((c.get("author") or {}).get("login") or "") not in BOT_LOGINS:
            continue  # anyone can write our marker; only our own comments count
        for rule in (INFO, REBASE):
            if mark(rule) in (c.get("body") or ""):
                t = when(c["createdAt"])
                reminded[rule] = max(t, reminded.get(rule, t))
    labeled: dict[str, datetime] = {}
    for ev in (node.get("timelineItems") or {}).get("nodes") or []:
        name = ((ev or {}).get("label") or {}).get("name")
        if name:
            t = when(ev["createdAt"])
            labeled[name] = max(t, labeled.get(name, t))
    return PR(
        number=int(node["number"]),
        created=when(node["createdAt"]),
        draft=bool(node.get("isDraft")),
        body=node.get("body") or "",
        login=str(author.get("login") or "ghost"),
        is_bot=author.get("__typename") == "Bot",
        association=str(node.get("authorAssociation") or ""),
        mergeable=str(node.get("mergeable") or "UNKNOWN"),
        head=str(node.get("headRefOid") or ""),
        labels=frozenset(n["name"] for n in (node.get("labels") or {}).get("nodes") or []),
        labeled=labeled,
        reminded=reminded,
    )


def open_prs(gh: GitHub, repo: str) -> tuple[list[PR], int]:
    owner, name = repo.split("/", 1)
    prs: list[PR] = []
    after: str | None = None
    cost = 0
    while True:
        data = gh.graphql(QUERY, {"owner": owner, "name": name, "after": after, "page": PAGE})
        cost += int((data.get("rateLimit") or {}).get("cost") or 0)
        conn = data["repository"]["pullRequests"]
        prs += [parse(n) for n in conn["nodes"] if n]
        if not conn["pageInfo"]["hasNextPage"]:
            return prs, cost
        after = conn["pageInfo"]["endCursor"]


# ---------------------------------------------------------------- git
def git_check(git_dir: str, numbers: list[int], remote: str = "origin", base: str = "HEAD") -> dict[int, bool | None]:
    """Fetch the heads as data and merge each into base in memory: True when the result is base's own
    tree (already in main), False when it is clean but changes something, None on a conflict.
    A pull request whose head could not be fetched or merged is left out."""
    git = ["git", "-c", "core.hooksPath=/dev/null", "-C", git_dir]

    def run(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run([*git, *args], input=stdin, capture_output=True, text=True, check=False)

    stale = run("for-each-ref", "--format=delete %(refname)", "refs/tidy/").stdout
    if stale:
        run("update-ref", "--stdin", stdin=stale)
    fetch = ("fetch", "--quiet", "--no-tags", "--no-write-fetch-head")
    specs = [f"+refs/pull/{n}/head:refs/tidy/pull/{n}" for n in numbers]
    if run(*fetch, "--stdin", remote, stdin="".join(f"{s}\n" for s in specs)).returncode:
        for s in specs:  # one missing head fails the whole batch: fetch the rest one by one
            run(*fetch, remote, s)
    have = set(run("for-each-ref", "--format=%(refname)", "refs/tidy/pull/").stdout.split())
    todo = [n for n in numbers if f"refs/tidy/pull/{n}" in have]
    head = run("rev-parse", "--verify", f"{base}^{{commit}}").stdout.strip()
    tree = run("rev-parse", "--verify", f"{head}^{{tree}}").stdout.strip()
    if not (head and tree and todo):
        return {}
    out: dict[int, bool | None] = {}
    lines = "".join(f"{head} refs/tidy/pull/{n}\n" for n in todo)
    batch = run("merge-tree", "--stdin", "--write-tree", "--no-messages", "--name-only", stdin=lines)
    words = batch.stdout.split("\0")
    i = 0
    if batch.returncode == 0:
        for n in todo:  # each merge: status (1 clean, 0 conflict), tree, conflicted names..., ""
            if i + 1 >= len(words):
                break
            clean, merged = words[i] == "1", words[i + 1]
            i += 2
            while i < len(words) and words[i]:
                i += 1
            i += 1
            out[n] = (merged == tree) if clean else None
    if len(out) == len(todo):
        return out
    out = {}  # a batch stops at the first merge git refuses: one at a time instead
    for n in todo:
        one = run("merge-tree", "--write-tree", "--no-messages", "--name-only", head, f"refs/tidy/pull/{n}")
        if one.returncode in (0, 1):
            out[n] = (one.stdout.split("\n", 1)[0].strip() == tree) if one.returncode == 0 else None
    return out


# ---------------------------------------------------------------- the rules
@dataclass(frozen=True)
class Step:
    kind: str  # remind, label (put back without a new reminder), unlabel, close, wait
    rule: str


ORDER = {"unlabel": 0, "close": 1, "remind": 2, "label": 2}


def skipped(pr: PR) -> str:
    why: str = pr_body.exempt(pr.draft, pr.login, pr.is_bot, pr.association)
    if not why and KEEP_OPEN in pr.labels:
        why = "labelled keep-open"
    return why


def holds(rule: str, pr: PR) -> bool | None:
    if rule == INFO:
        return bool(pr_body.missing(pr.body))
    if pr.conflicts is not None:
        return pr.conflicts
    if pr.mergeable in ("CONFLICTING", "MERGEABLE"):
        return pr.mergeable == "CONFLICTING"
    return None


def plan(pr: PR, now: datetime) -> list[Step]:
    if skipped(pr):
        return []
    if pr.in_main:
        return [Step("close", IN_MAIN)]
    steps = []
    for rule in (INFO, REBASE):
        h = holds(rule, pr)
        if h is None:
            continue
        labelled = rule in pr.labels
        if not h:
            if labelled:
                steps.append(Step("unlabel", rule))
            continue
        reminded = pr.reminded.get(rule)
        put = pr.labeled.get(rule)
        current = reminded is not None and (put is None or reminded >= put - SLACK)
        if not labelled:
            recent = reminded is not None and now - reminded < SLACK
            steps.append(Step("label" if recent else "remind", rule))
        elif reminded is None or not current:
            steps.append(Step("remind", rule))  # labelled by hand, or our reminder is from an earlier round
        elif now - reminded >= timedelta(days=DAYS[rule]):
            return [Step("close", rule)]
        else:
            steps.append(Step("wait", rule))
    return steps


def writes(steps: list[Step]) -> int:
    kinds = [s.kind for s in steps]
    if "close" in kinds:
        return 2  # a comment, then the close
    return ("remind" in kinds) + any(k in ("remind", "label") for k in kinds) + kinds.count("unlabel")


def rank(pr: PR, steps: list[Step]) -> tuple[int, datetime]:
    return min(ORDER.get(s.kind, 9) for s in steps), pr.created


# ---------------------------------------------------------------- writing
def text(template: str, pr: PR, rule: str) -> str:
    named = " and ".join(f'"{p}"' for p in pr_body.missing(pr.body)) or "a part"
    return template.format(missing=named, days=DAYS.get(rule, 0))


def apply(gh: GitHub, repo: str, pr: PR, steps: list[Step]) -> None:
    issue = f"{API}/repos/{repo}/issues/{pr.number}"
    for s in steps:
        if s.kind == "close":
            body = f"{mark('closed-' + s.rule)}\n{text(CLOSE[s.rule], pr, s.rule)}"
            gh.call("POST", f"{issue}/comments", {"body": body})
            gh.call("PATCH", f"{API}/repos/{repo}/pulls/{pr.number}", {"state": "closed"})
            return
    reminders = [s.rule for s in steps if s.kind == "remind"]
    if reminders:
        body = "\n\n".join(f"{mark(r)}\n{text(REMIND[r], pr, r)}" for r in reminders)
        gh.call("POST", f"{issue}/comments", {"body": body})
    add = [s.rule for s in steps if s.kind in ("remind", "label")]
    if add:
        gh.call("POST", f"{issue}/labels", {"labels": add})
    for s in steps:
        if s.kind == "unlabel":
            try:
                gh.call("DELETE", f"{issue}/labels/{urllib.parse.quote(s.rule)}")
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise


def ensure_labels(gh: GitHub, repo: str) -> int:
    made = 0
    for name, (color, description) in LABELS.items():
        try:
            gh.call("GET", f"{API}/repos/{repo}/labels/{urllib.parse.quote(name)}")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            gh.call("POST", f"{API}/repos/{repo}/labels", {"name": name, "color": color, "description": description})
            made += 1
    return made


def drafts() -> bool:
    return any(DRAFT_MARK in m for m in [*REMIND.values(), *CLOSE.values()])


# ---------------------------------------------------------------- a run
@dataclass
class Report:
    write: bool
    read: int = 0
    cost: int = 0
    skipped: Counter[str] = field(default_factory=Counter)
    unknown: int = 0  # GitHub and git can't say whether it conflicts
    git: str = "not checked (no --git)"
    planned: Counter[tuple[str, str]] = field(default_factory=Counter)  # (kind, rule) over every pull request
    done: list[tuple[int, list[Step]]] = field(default_factory=list)  # within the cap
    later: int = 0  # pull requests left for the next runs by the cap
    used: int = 0

    def markdown(self) -> str:
        head = "## pr-tidy" + ("" if self.write else " (dry run: nothing was written)")
        skip = ", ".join(f"{why} {n}" for why, n in sorted(self.skipped.items())) or "none"
        lines = [
            head,
            "",
            f"{self.read} open pull requests read (GraphQL cost {self.cost}). Left alone: {skip}.",
            f"Already in main: {self.git}. Conflict unknown (GitHub still computing): {self.unknown}.",
            "",
            "| | already-in-main | needs-info | needs-rebase |",
            "| --- | --- | --- | --- |",
        ]
        for kind in ("close", "remind", "label", "unlabel", "wait"):
            row = [str(self.planned[(kind, r)]) for r in (IN_MAIN, INFO, REBASE)]
            lines.append(f"| {kind} | {' | '.join(row)} |")
        verb = "Wrote" if self.write else "Would write"
        lines += [
            "",
            f"{verb} {self.used} of {MAX_WRITES} writes this run, for {len(self.done)} pull requests; "
            f"{self.later} more wait for the next runs.",
        ]
        if self.done:
            lines += ["", "<details><summary>This run</summary>", ""]
            for n, steps in self.done:
                lines.append(f"- #{n}: " + ", ".join(f"{s.kind} {s.rule}" for s in steps if s.kind != "wait"))
            lines += ["", "</details>"]
        return "\n".join(lines) + "\n"


def tidy(
    gh: GitHub,
    repo: str,
    now: datetime,
    git_dir: str | None = None,
    remote: str = "origin",
    cap: int = MAX_WRITES,
) -> Report:
    if gh.write and drafts():
        raise SystemExit("pr-tidy: the messages are still drafts; rewrite them before turning PR_TIDY on")
    report = Report(write=gh.write)
    prs, report.cost = open_prs(gh, repo)
    report.read = len(prs)
    for pr in prs:
        why = skipped(pr)
        if why:
            report.skipped[why.split(" (")[0]] += 1
    if git_dir:
        todo = [p.number for p in prs if not skipped(p)]
        found = git_check(git_dir, todo, remote)
        for i, p in enumerate(prs):
            if p.number in found:
                prs[i] = replace(p, in_main=found[p.number] is True, conflicts=found[p.number] is None)
        report.git = f"{sum(1 for v in found.values() if v is True)} of {len(found)} merged in memory"
    report.unknown = sum(1 for p in prs if not skipped(p) and holds(REBASE, p) is None)
    todo_plans = []
    for pr in prs:
        steps = plan(pr, now)
        for s in steps:
            report.planned[(s.kind, s.rule)] += 1
        if writes(steps):
            todo_plans.append((pr, steps))
    todo_plans.sort(key=lambda ps: rank(*ps))
    budget = cap
    if gh.write and any(s.kind in ("remind", "label") for _, steps in todo_plans for s in steps):
        budget -= ensure_labels(gh, repo)
    for pr, steps in todo_plans:
        need = writes(steps)
        if need > budget:
            report.later += 1
            continue
        if gh.write:
            apply(gh, repo, pr, steps)
        budget -= need
        report.done.append((pr.number, steps))
    report.used = cap - budget
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""), help="OWNER/NAME")
    ap.add_argument("--git", help="a clone of main with full history, for the already-in-main rule")
    ap.add_argument("--remote", default="origin", help="where --git fetches the pull requests' heads from")
    ap.add_argument("--dry-run", action="store_true", help="never write, whatever PR_TIDY says")
    args = ap.parse_args(argv)
    if "/" not in args.repo:
        ap.error("--repo OWNER/NAME (or GITHUB_REPOSITORY)")
    write = os.environ.get("PR_TIDY", "").strip().lower() == "on" and not args.dry_run
    if write and drafts():
        print("pr-tidy: the messages are still drafts; rewrite them before turning PR_TIDY on")
        return 1
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    report = tidy(GitHub(token, write), args.repo, datetime.now(timezone.utc), args.git, args.remote)
    md = report.markdown()
    print(md)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
