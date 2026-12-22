#!/usr/bin/env python3
"""Open pull requests that look like the same work, as a report. Stdlib only, no model.

    GITHUB_TOKEN=... python3 scripts/pr_triage.py report --repo OWNER/NAME --md report.md --plan plan.json
    GITHUB_TOKEN=... python3 scripts/pr_triage.py apply --repo OWNER/NAME --plan plan.json [--dry-run]

report  Reads the open pull requests over the GitHub API (GET and GraphQL
        queries only) and groups the ones that look like the same work:
          - they close the same issue;
          - their changed files overlap and their titles are alike;
          - two authors, joined by a reference (one names the other, or an
            issue names both), who change the same function or the same
            rarely changed file (an "overlap", the weaker kind).
        It also flags pairs in a group that change the same lines. The
        Markdown report lists facts only (age, size, checks, approvals):
        a maintainer picks what to keep. Nothing is checked out or run.
apply   The only part that writes, and only when asked: one label per pull
        request in a group and one comment per group, on its oldest pull
        request. The comment is found by a marker and edited in place, so a
        second run changes nothing. Its only input is plan.json, which holds
        pull request numbers and nothing a contributor wrote: no title or
        body ever reaches a comment.

Text from pull requests is data. It is matched with regular expressions and
compared; in the report it is escaped; it never reaches a shell.
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

API = "https://api.github.com"
REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
SCHEMA = 1

# ---------------------------------------------------------------- thresholds
FILES_JACCARD = 0.5  # share of changed files two pull requests have in common
TITLE_JACCARD = 0.3  # share of title words two pull requests have in common
MAX_FANOUT = 12  # an issue with more neighbours than this is a tracker, not a topic
RARE_FILE = 20  # "rarely changed": at most this many open pull requests change the file,
RARE_SHARE = 0.03  # or this share of them, when the pile is large enough for that to be more
MAX_GROUP = 8  # a weaker link never grows a group past this size
COHESION = 0.5  # nor joins two groups unless this share of their pairs is linked
MAX_PATCHES = 700  # pull requests whose hunks are read in one run (one request each)
MAX_WRITES = 30  # groups labelled and commented in one run

# Not code: a shared lock file or README says nothing about the work.
IGNORED_FILE = re.compile(
    r"(^|/)(README[^/]*|CHANGELOG[^/]*|[^/]*\.md|[^/]*\.lock|package-lock\.json|"
    r"brain-lock[^/]*\.txt|requirements-tools\.txt)$|^docs/"
)


# ---------------------------------------------------------------- GitHub
class GitHubError(RuntimeError):
    pass


class GitHub:
    """The few calls this script makes. Tests pass a fake `send`."""

    def __init__(self, token: str, repo: str, send=None):
        if not REPO.match(repo):
            raise GitHubError(f"not an OWNER/NAME repository: {repo!r}")
        self.owner, self.name = repo.split("/")
        self.repo = repo
        self.token = token
        self.send = send or self._send
        self.calls = 0

    def _send(self, method: str, url: str, payload: dict | None) -> tuple[int, bytes]:
        data = None if payload is None else json.dumps(payload).encode()
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "freefall-pr-triage")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def call(self, method: str, path: str, payload: dict | None = None):
        """One request to api.github.com, retried on a server error. Errors
        carry the status and the path only, never a header or a body."""
        if not path.startswith("/"):
            raise GitHubError(f"not an API path: {path!r}")
        status, body = 599, b""
        for attempt in range(4):
            self.calls += 1
            try:
                status, body = self.send(method, API + path, payload)
            except (urllib.error.URLError, TimeoutError):
                status, body = 599, b""
            if status < 500:
                break
            time.sleep(2 * attempt)
        if status >= 400:
            raise GitHubError(f"{method} {path.split('?')[0]}: HTTP {status}")
        return json.loads(body) if body else None

    def graphql(self, query: str, **variables):
        out = self.call("POST", "/graphql", {"query": query, "variables": variables})
        if not isinstance(out, dict) or out.get("errors") or not out.get("data"):
            kinds = sorted({str(e.get("type", "error")) for e in (out or {}).get("errors", [])})
            raise GitHubError(f"GraphQL query failed: {', '.join(kinds) or 'no data'}")
        return out["data"]

    def rest(self, method: str, tail: str, payload: dict | None = None):
        return self.call(method, f"/repos/{self.owner}/{self.name}{tail}", payload)


CITED = """
fragment cited on CrossReferencedEvent {
  isCrossRepository
  source { __typename ... on PullRequest { number } ... on Issue { number } }
}
"""
PULLS = (
    """
query($owner: String!, $name: String!, $cursor: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: 40, after: $cursor, orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title body createdAt isDraft additions deletions changedFiles mergeable reviewDecision
        author { login }
        labels(first: 20) { nodes { name } }
        files(first: 100) { nodes { path } }
        closingIssuesReferences(first: 10) { nodes { number } }
        reviews(states: [APPROVED]) { totalCount }
        commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
        timelineItems(first: 40, itemTypes: [CROSS_REFERENCED_EVENT]) { nodes { ...cited } }
      }
    }
  }
}
"""
    + CITED
)
# Who names an issue that an open pull request names. The numbers in the
# aliases are integers this script parsed, never text from a pull request.
ISSUE = (
    "n%d: issueOrPullRequest(number: %d) { __typename ... on Issue { "
    "timelineItems(first: 40, itemTypes: [CROSS_REFERENCED_EVENT]) { nodes { ...cited } } } }"
)
ISSUES = "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { %s } }" + CITED


def fetch(gh: GitHub) -> dict:
    """Every open pull request, and who names the issues they name."""
    nodes, cursor = [], None
    while True:
        page = gh.graphql(PULLS, owner=gh.owner, name=gh.name, cursor=cursor)["repository"]["pullRequests"]
        nodes += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            break
        cursor = page["pageInfo"]["endCursor"]
    open_numbers = {n["number"] for n in nodes}
    named = sorted({x for pr in map(parse, nodes) for x in pr.closes | pr.mentions} - open_numbers)[-400:]
    issues: dict[str, list] = {}
    for i in range(0, len(named), 40):
        fields = " ".join(ISSUE % (n, n) for n in named[i : i + 40])
        try:
            got = gh.graphql(ISSUES % fields, owner=gh.owner, name=gh.name)["repository"]
        except GitHubError:
            continue  # a number that is no issue here (a typo, another repository's)
        for key, node in got.items():
            if node and node.get("__typename") == "Issue":
                issues[key[1:]] = node["timelineItems"]["nodes"]
    return {"repo": gh.repo, "prs": nodes, "issues": issues, "patches": {}}


HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@ ?(.*)$", re.M)
TYPE_SCOPE = re.compile(r"\b(class|struct|enum|impl|extension|interface|trait|protocol)\b")


def function_heading(heading: str) -> str:
    """The heading of a hunk when it names a function, else "". A class or
    an import line as heading only says "somewhere in this file"."""
    head = heading.split("(")[0]
    return heading if "(" in heading and not TYPE_SCOPE.search(head) else ""


def hunks_of(files: list) -> dict[str, list]:
    """{file: [[first line, last line, heading], ...]} from the patches of a
    pull request: the lines of the base it replaces, and the function git
    names in the hunk header."""
    out: dict[str, list] = {}
    for f in files:
        name = f.get("filename")
        if not isinstance(name, str) or IGNORED_FILE.search(name):
            continue
        rows = []
        for m in HUNK.finditer(f.get("patch") or ""):
            start, count = int(m[1]), int(m[2]) if m[2] is not None else 1
            rows.append([start, start + max(count, 1) - 1, function_heading(m[3].strip()[:120])])
        out[name] = rows
    return out


# ---------------------------------------------------------------- facts
@dataclass
class PR:
    number: int
    title: str
    author: str
    created: str
    draft: bool
    additions: int
    deletions: int
    changed_files: int
    mergeable: str
    review: str
    approvals: int
    checks: str
    labels: list[str]
    files: set[str]  # code files only (IGNORED_FILE dropped)
    words: frozenset[str]  # the normalized title
    closes: set[int]
    mentions: set[int]
    cited_by: set[int]  # issues and pull requests whose text names this one
    cited_by_issues: set[int]


COMMENT = re.compile(r"<!--.*?-->", re.S)
FENCE = re.compile(r"```.*?```", re.S)
CLOSING = re.compile(r"\b(?:fix(?:e[sd])?|close[sd]?|resolve[sd]?)\b:?\s+((?:#\d{1,7}(?:\s*(?:,|and|&)\s*)?)+)", re.I)
NUMBER = re.compile(r"(?<![\w&/#])#(\d{1,7})\b")
PREFIX = re.compile(r"^\s*(?:\[[^\]]*\]\s*)*(?:[a-z]+(?:\([^)]*\))?!?:\s*)?", re.I)
STOP = frozenset(
    "a an and are as at be by for from in into is it its of on or that the this to when with not no "
    "fix fixes fixed feat add adds added make makes use uses keep keeps".split()
)


def title_words(title: str) -> frozenset[str]:
    """A title without its `fix(scope):` prefix, issue numbers and filler words."""
    text = NUMBER.sub(" ", PREFIX.sub("", title, count=1)).lower()
    return frozenset(w for w in re.findall(r"[a-z][a-z0-9_]{2,}", text) if w not in STOP)


def references(title: str, body: str) -> tuple[set[int], set[int]]:
    """(numbers after Fixes/Closes/Resolves, every other #N) in a title and
    body. HTML comments and code blocks are skipped: the template's
    `Fixes #NNN`, a pasted log."""
    text = title + "\n" + FENCE.sub(" ", COMMENT.sub(" ", body or ""))
    closes = {int(n) for found in CLOSING.findall(text) for n in re.findall(r"\d+", found)}
    mentions = {int(n) for n in NUMBER.findall(text)} - closes
    return closes - {0}, mentions - {0}


def cited(events: list) -> tuple[set[int], set[int]]:
    """(every number, the issues among them) that name this one, same repository only."""
    numbers, issues = set(), set()
    for ev in events or []:
        src = (ev or {}).get("source") or {}
        if "number" in src and not ev.get("isCrossRepository"):
            numbers.add(int(src["number"]))
            if src.get("__typename") == "Issue":
                issues.add(int(src["number"]))
    return numbers, issues


def parse(node: dict) -> PR:
    number = int(node["number"])
    title = node.get("title") or ""
    closes, mentions = references(title, node.get("body") or "")
    closes |= {int(n["number"]) for n in node["closingIssuesReferences"]["nodes"]}
    cited_by, cited_by_issues = cited(node["timelineItems"]["nodes"])
    commit = (node["commits"]["nodes"] or [{}])[0].get("commit") or {}
    return PR(
        number=number,
        title=title,
        author=(node.get("author") or {}).get("login") or "ghost",
        created=node["createdAt"],
        draft=bool(node["isDraft"]),
        additions=int(node["additions"]),
        deletions=int(node["deletions"]),
        changed_files=int(node["changedFiles"]),
        mergeable=node.get("mergeable") or "UNKNOWN",
        review=node.get("reviewDecision") or "NONE",
        approvals=int(node["reviews"]["totalCount"]),
        checks=(commit.get("statusCheckRollup") or {}).get("state") or "NONE",
        labels=[l["name"] for l in node["labels"]["nodes"]],
        files={f["path"] for f in node["files"]["nodes"] if not IGNORED_FILE.search(f["path"])},
        words=title_words(title),
        closes=closes - {number},
        mentions=mentions - closes - {number},
        cited_by=cited_by - {number},
        cited_by_issues=cited_by_issues,
    )


def is_bot(pr: PR) -> bool:
    return pr.author.endswith("[bot]") or pr.author in ("dependabot", "ghost")


def jaccard(a, b) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


# ---------------------------------------------------------------- links
def reference_links(prs: dict[int, PR], issues: dict[str, list], max_fanout: int) -> dict[tuple[int, int], str]:
    """Pairs of open pull requests joined by a reference somebody wrote, and
    how: `mentions` (one names the other), `issue #N` (an issue names both,
    or both name it), `issues #N and #M` (each has its own issue, and those
    name each other). An issue with more than `max_fanout` neighbours is a
    tracker and joins nothing."""
    near: dict[int, set[int]] = defaultdict(set)  # issue -> the pull requests and issues next to it
    is_issue: set[int] = set()
    links: dict[tuple[int, int], str] = {}
    for pr in prs.values():
        for other in (pr.closes | pr.mentions | pr.cited_by) & prs.keys():
            links[min(pr.number, other), max(pr.number, other)] = "mentions"
        for n in (pr.closes | pr.mentions | pr.cited_by_issues) - prs.keys():
            near[n].add(pr.number)
        is_issue |= pr.cited_by_issues
    for key, events in issues.items():
        n = int(key)
        is_issue.add(n)
        numbers, from_issues = cited(events)
        near[n] |= numbers - {n}
        is_issue |= from_issues
        for m in from_issues - {n}:
            near[m].add(n)
    topics = {n: around for n, around in near.items() if n in is_issue and len(around) <= max_fanout}
    for n in sorted(topics):
        for a, b in itertools.combinations(sorted(topics[n] & prs.keys()), 2):
            links.setdefault((a, b), f"issue #{n}")
    for n in sorted(topics):
        for m in sorted(topics[n] & topics.keys()):
            for a, b in itertools.product(sorted(topics[n] & prs.keys()), sorted(topics[m] & prs.keys())):
                if n < m and a != b:
                    links.setdefault((min(a, b), max(a, b)), f"issues #{n} and #{m}")
    return links


def same_code(a: PR, b: PR, touched: Counter, hunks: dict[int, dict], rare_file: int) -> list[str]:
    """Why two pull requests change the same code: the same function (the
    heading git prints in a hunk header) of the same file, or a file that few
    open pull requests change. Empty when neither holds."""
    why = []
    for path in sorted(a.files & b.files):
        ha = {h[2] for h in hunks.get(a.number, {}).get(path, []) if h[2]}
        hb = {h[2] for h in hunks.get(b.number, {}).get(path, []) if h[2]}
        if ha & hb:
            why.append(f"{path}: {sorted(ha & hb)[0]}")
        elif touched[path] <= rare_file:
            why.append(f"{path} ({touched[path]} open PRs change it)")
    return why


def same_lines(a: int, b: int, hunks: dict[int, dict]) -> list[str]:
    """Files where both replace the same lines of the base. Approximate: the
    two branches may start from different commits of main."""
    out = []
    for path in sorted(hunks.get(a, {}).keys() & hunks.get(b, {}).keys()):
        for x, y in itertools.product(hunks[a][path], hunks[b][path]):
            if x[0] <= y[1] and y[0] <= x[1]:
                out.append(f"{path}:{max(x[0], y[0])}-{min(x[1], y[1])}")
                break
    return out


@dataclass
class Edge:
    a: int
    b: int
    tier: int  # 0 the same issue closed, 1 files and titles, 2 linked and the same code
    why: str
    rank: int = 0  # within a tier, lower joins first


def linked_pairs(prs: dict[int, PR], links: dict) -> list[tuple[int, int]]:
    """Linked pairs worth reading hunks for: two authors, a code file in common."""
    return [(a, b) for a, b in sorted(links) if prs[a].author != prs[b].author and prs[a].files & prs[b].files]


def find_edges(prs: dict[int, PR], links: dict, hunks: dict[int, dict], opts) -> list[Edge]:
    edges: dict[tuple[int, int], Edge] = {}
    closers: dict[int, list[int]] = defaultdict(list)
    by_file: dict[str, list[int]] = defaultdict(list)
    for pr in prs.values():
        for n in pr.closes:
            closers[n].append(pr.number)
        for path in pr.files:
            by_file[path].append(pr.number)
    for n, numbers in sorted(closers.items()):
        for a, b in itertools.combinations(sorted(numbers), 2):
            edges.setdefault((a, b), Edge(a, b, 0, f"both close #{n}"))
    sharing = {pair for numbers in by_file.values() for pair in itertools.combinations(sorted(numbers), 2)}
    for a, b in sorted(sharing):
        files, titles = jaccard(prs[a].files, prs[b].files), jaccard(prs[a].words, prs[b].words)
        if files >= opts.files and titles >= opts.titles:
            edges.setdefault((a, b), Edge(a, b, 1, f"files overlap {files:.2f}, titles {titles:.2f}"))
    touched = Counter({path: len(numbers) for path, numbers in by_file.items()})
    rare = max(opts.rare_file, round(RARE_SHARE * len(prs)))  # the pile grows, so the bar grows with it
    for a, b in linked_pairs(prs, links):  # one author's own stack is not a duplicate
        code = same_code(prs[a], prs[b], touched, hunks, rare)
        if code and (a, b) not in edges:
            how = "one mentions the other" if links[a, b] == "mentions" else f"linked by {links[a, b]}"
            rank = 0 if links[a, b] == "mentions" else 1 if links[a, b].startswith("issue ") else 2
            edges[a, b] = Edge(a, b, 2, f"{how}; same code: {'; '.join(code[:2])}", rank)
    return sorted(edges.values(), key=lambda e: (e.tier, e.rank, e.a, e.b))


def group(edges: list[Edge], max_group: int, cohesion: float = COHESION) -> tuple[list[list[int]], list[Edge]]:
    """Groups joined by the edges, strongest first. Closing the same issue
    always joins. A weaker edge joins two groups only while the result stays
    within `max_group` and at least `cohesion` of the pairs across the two are
    linked; otherwise it is returned as left over. So a busy file cannot
    chain a hundred pull requests into one group."""
    linked = {(e.a, e.b) for e in edges}
    members: dict[int, list[int]] = {}
    home: dict[int, int] = {}
    left = []
    for e in edges:
        for n in (e.a, e.b):
            if n not in home:
                home[n], members[n] = n, [n]
        ra, rb = sorted((home[e.a], home[e.b]))
        if ra == rb:
            continue
        across = sum((min(x, y), max(x, y)) in linked for x in members[ra] for y in members[rb])
        size = len(members[ra]) + len(members[rb])
        if e.tier > 0 and (size > max_group or across < cohesion * len(members[ra]) * len(members[rb])):
            left.append(e)
            continue
        for n in members[rb]:
            home[n] = ra
        members[ra] = sorted(members[ra] + members.pop(rb))
    return [g for _, g in sorted(members.items()) if len(g) > 1], left


def analyse(snapshot: dict, opts, read_hunks=None) -> dict:
    """The whole analysis, from the API answers to the plain numbers the
    report and `apply` read. `read_hunks(number)` fetches the hunks of a pull
    request (one request); without it only the snapshot's are used."""
    everyone = {pr.number: pr for pr in map(parse, snapshot["prs"])}
    prs = {n: pr for n, pr in everyone.items() if not is_bot(pr) and opts.skip_label not in pr.labels}
    links = reference_links(prs, snapshot.get("issues") or {}, opts.max_fanout)
    hunks = {int(n): h for n, h in (snapshot.get("patches") or {}).items() if int(n) in prs}
    need = Counter(n for pair in linked_pairs(prs, links) for n in pair)
    wanted = [n for n, _ in sorted(need.items(), key=lambda kv: (-kv[1], kv[0])) if n not in hunks]
    budget = opts.max_patches if read_hunks else 0
    for n in wanted[:budget]:
        hunks[n] = read_hunks(n)
    budget -= min(budget, len(wanted))
    edges = find_edges(prs, links, hunks, opts)
    groups, left = group(edges, opts.max_group)
    place = {n: i for i, numbers in enumerate(groups) for n in numbers}
    clusters = []
    for i, numbers in enumerate(groups):
        inside = [e for e in edges if place.get(e.a) == i and place.get(e.b) == i]
        for n in numbers:
            if n not in hunks and budget > 0:
                hunks[n], budget = read_hunks(n), budget - 1
        clusters.append(
            {
                "id": f"g{numbers[0]}",
                "kind": "duplicate" if any(e.tier < 2 for e in inside) else "overlap",
                "prs": numbers,
                "pairs": [{"a": e.a, "b": e.b, "why": e.why} for e in inside],
                "same_lines": [
                    {"a": a, "b": b, "where": where[:3]}
                    for a, b in itertools.combinations(numbers, 2)
                    if (where := same_lines(a, b, hunks))
                ],
            }
        )
    return {
        "schema": SCHEMA,
        "repo": snapshot["repo"],
        "open": len(everyone),
        "compared": len(prs),
        "hunks_read": len(hunks),
        "hunks_skipped": max(0, len(wanted) - opts.max_patches) if read_hunks else 0,
        "clusters": clusters,
        "left_over": [{"a": e.a, "b": e.b, "why": e.why} for e in left],
        "facts": {str(n): facts(prs[n]) for n in sorted({*place, *(n for e in left for n in (e.a, e.b))})},
    }


def facts(pr: PR) -> dict:
    return {
        "title": pr.title,
        "author": pr.author,
        "created": pr.created,
        "draft": pr.draft,
        "additions": pr.additions,
        "deletions": pr.deletions,
        "files": pr.changed_files,
        "checks": pr.checks,
        "review": pr.review,
        "approvals": pr.approvals,
        "mergeable": pr.mergeable,
        "closes": sorted(pr.closes),
    }


# ---------------------------------------------------------------- report
ESCAPE = {"&": "&amp;", "<": "&lt;", ">": "&gt;", "|": "&#124;", "@": "&#64;", "#": "&#35;", "`": "&#96;"}
ESCAPE |= {c: "\\" + c for c in "*_[]~\\"}


def plain(text: str, limit: int = 90) -> str:
    """Somebody else's text as inert Markdown: one line, capped, no markup,
    no mention, no link, no issue reference."""
    line = "".join(c if c.isprintable() else " " for c in " ".join(str(text).split()))
    if len(line) > limit:
        line = line[: limit - 1] + "…"
    return "".join(ESCAPE.get(c, c) for c in line)


def days_old(created: str, now: datetime) -> int:
    return max(0, (now - datetime.fromisoformat(created.replace("Z", "+00:00"))).days)


def numbers_of(clusters: list) -> int:
    return sum(len(c["prs"]) for c in clusters)


def render_group(c: dict, result: dict, url: str, now: datetime) -> list[str]:
    f = result["facts"]
    lines = [
        f"### {c['id']}: " + ", ".join(f"[#{n}]({url}/pull/{n})" for n in c["prs"]),
        "",
        "| PR | Title | Author | Age | Size | Files | Checks | Review | Merge | Closes |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for n in c["prs"]:
        r = f[str(n)]
        review = r["review"].replace("_", " ").lower() + (f" ({r['approvals']} approved)" if r["approvals"] else "")
        closes = ", ".join(f"[#{i}]({url}/issues/{i})" for i in r["closes"]) or "-"
        lines.append(
            f"| [#{n}]({url}/pull/{n}) | {plain(r['title'])}{' (draft)' if r['draft'] else ''} "
            f"| {plain(r['author'], 40)} | {days_old(r['created'], now)} d | +{r['additions']} -{r['deletions']} "
            f"| {r['files']} | {r['checks'].lower()} | {review} | {r['mergeable'].lower()} | {closes} |"
        )
    oldest = min(c["prs"], key=lambda n: (f[str(n)]["created"], n))
    smallest = min(c["prs"], key=lambda n: (f[str(n)]["additions"] + f[str(n)]["deletions"], n))
    approved = [n for n in c["prs"] if f[str(n)]["approvals"]]
    ready = [n for n in c["prs"] if f[str(n)]["checks"] == "SUCCESS" and f[str(n)]["mergeable"] == "MERGEABLE"]
    lines += [
        "",
        f"Facts for the choice: oldest #{oldest}; smallest #{smallest}; "
        f"approved: {', '.join(f'#{n}' for n in approved) or 'none'}; "
        f"checks pass and no conflict with main: {', '.join(f'#{n}' for n in ready) or 'none'}.",
        "",
    ]
    lines += [f"- #{p['a']} and #{p['b']}: {plain(p['why'], 300)}" for p in c["pairs"]]
    lines += [
        f"- #{p['a']} and #{p['b']} change the same lines: {plain(', '.join(p['where']), 300)}" for p in c["same_lines"]
    ]
    for p in result["left_over"]:  # a link to a pull request outside this group
        for mine, other in ((p["a"], p["b"]), (p["b"], p["a"])):
            if mine in c["prs"]:
                r = f[str(other)]
                lines.append(
                    f"- also: #{mine} and [#{other}]({url}/pull/{other}) ({plain(r['title'], 70)}, "
                    f"{plain(r['author'], 40)}, +{r['additions']} -{r['deletions']}): {plain(p['why'], 300)}"
                )
    return [*lines, ""]


def render(result: dict, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    url = f"https://github.com/{result['repo']}"
    clusters = result["clusters"]
    dup = [c for c in clusters if c["kind"] == "duplicate"]
    over = [c for c in clusters if c["kind"] == "overlap"]
    lines = [
        "# Pull request triage",
        "",
        f"{result['open']} open pull requests, {result['compared']} compared (bots and the skip label left out). "
        f"**{len(clusters)} group(s) with {numbers_of(clusters)} pull requests**: "
        f"{len(dup)} likely duplicates ({numbers_of(dup)} pull requests) and "
        f"{len(over)} overlaps ({numbers_of(over)} pull requests). {len(result['left_over'])} more linked pairs "
        "are listed under their groups (`also:`).",
        "",
        "Found by rules, not by a model (`scripts/pr_triage.py`). A group is a reason to look, not a verdict: "
        "the tables list facts and a maintainer picks what to keep. Nothing here closes or changes a pull request.",
        "",
        "- **Likely duplicate**: two pull requests close the same issue, or change mostly the same files under "
        "similar titles.",
        "- **Overlap**: two authors, joined by a reference (one names the other, or an issue names both), "
        "change the same function or the same rarely changed file.",
        "- **also**: a pair that matched the overlap rule but is not one group, because the other pull requests "
        "of the group are not linked to it.",
        "- **Same lines**: both replace the same lines of a file, so the second one to land needs a rebase. "
        "Approximate when the branches start from different commits.",
        "",
    ]
    if result["hunks_skipped"]:
        lines += [
            f"Hunks were read for {result['hunks_read']} pull requests; {result['hunks_skipped']} more wait for "
            "the next run (request budget), so some overlaps are missing.",
            "",
        ]
    for title, chosen in (("Likely duplicates", dup), ("Overlaps", over)):
        if chosen:
            lines += [f"## {title}", ""]
            for c in chosen:
                lines += render_group(c, result, url, now)
    return "\n".join(lines)


# ---------------------------------------------------------------- apply
MARKER = "<!-- freefall-pr-triage -->"
LABEL = re.compile(r"^[\w .:/+-]{1,50}$")


def checked(result) -> list[dict]:
    """plan.json as `apply` trusts it: groups of pull request numbers and a
    kind. Anything else in the file is ignored, and a file of another shape
    is refused."""

    def number(n) -> int:
        if type(n) is not int or not 0 < n < 10_000_000:
            raise ValueError(f"not a pull request number: {n!r}")
        return n

    if not isinstance(result, dict) or result.get("schema") != SCHEMA or not isinstance(result.get("clusters"), list):
        raise ValueError("not a plan.json of this version")
    out = []
    for c in result["clusters"][:500]:
        if (
            not isinstance(c, dict)
            or c.get("kind") not in ("duplicate", "overlap")
            or not isinstance(c.get("prs"), list)
        ):
            raise ValueError("a group has the wrong shape")
        numbers = sorted({number(n) for n in c["prs"]})
        if not 2 <= len(numbers) <= 50:
            raise ValueError("a group needs 2 to 50 pull requests")
        out.append({"kind": c["kind"], "prs": numbers})
    return out


def comment_body(numbers: list[int], kind: str, run_url: str) -> str:
    """Built from numbers only: nothing a contributor wrote is repeated."""
    others = ", ".join(f"#{n}" for n in numbers[1:])
    what = "may do the same work as" if kind == "duplicate" else "may overlap with"
    tail = f" Report: {run_url}" if run_url else ""
    return (
        f"{MARKER}\nThis pull request {what} {others}. Found by rules (`scripts/pr_triage.py`), not by a review: "
        f"a maintainer decides, and nothing is closed automatically.{tail}"
    )


def apply(
    gh: GitHub, result, *, label: str, kinds: set[str], run_url: str = "", dry_run: bool = False, out=print
) -> int:
    """Label every pull request of each group and keep one comment on its
    oldest one. A second run with the same groups changes nothing."""
    if not LABEL.match(label):
        raise ValueError(f"label name not allowed: {label!r}")
    done = 0
    for c in [c for c in checked(result) if c["kind"] in kinds][:MAX_WRITES]:
        anchor = c["prs"][0]
        for n in c["prs"]:
            out(f"label #{n}: {label}")
            if not dry_run:
                gh.rest("POST", f"/issues/{n}/labels", {"labels": [label]})
        mine = [
            x
            for x in gh.rest("GET", f"/issues/{anchor}/comments?per_page=100") or []
            if str(x.get("body") or "").startswith(MARKER) and (x.get("user") or {}).get("type") == "Bot"
        ]
        # The run link changes every day: an existing comment about the same
        # pull requests is left alone, not edited daily.
        if mine and str(mine[0]["body"]).startswith(comment_body(c["prs"], c["kind"], "")):
            out(f"comment on #{anchor}: unchanged")
        elif mine:
            out(f"comment on #{anchor}: update")
            if not dry_run:
                body = {"body": comment_body(c["prs"], c["kind"], run_url)}
                gh.rest("PATCH", f"/issues/comments/{int(mine[0]['id'])}", body)
        else:
            out(f"comment on #{anchor}: new")
            if not dry_run:
                gh.rest("POST", f"/issues/{anchor}/comments", {"body": comment_body(c["prs"], c["kind"], run_url)})
        done += 1
    return done


# ---------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report")
    r.add_argument("--repo", required=True)
    r.add_argument("--md", type=Path)
    r.add_argument("--json", type=Path, help="everything in the report, as data")
    r.add_argument("--plan", type=Path, help="the groups as numbers only: the input of `apply`")
    r.add_argument("--snapshot", type=Path, help="read the API answers from this file, not the network")
    r.add_argument("--save-snapshot", type=Path, help="write the API answers here (holds pull request text)")
    r.add_argument("--files", type=float, default=FILES_JACCARD)
    r.add_argument("--titles", type=float, default=TITLE_JACCARD)
    r.add_argument("--max-fanout", type=int, default=MAX_FANOUT)
    r.add_argument("--rare-file", type=int, default=RARE_FILE)
    r.add_argument("--max-group", type=int, default=MAX_GROUP)
    r.add_argument("--max-patches", type=int, default=MAX_PATCHES)
    r.add_argument("--skip-label", default=os.environ.get("TRIAGE_SKIP_LABEL") or "not-duplicate")
    a = sub.add_parser("apply")
    a.add_argument("--repo", required=True)
    a.add_argument("--plan", type=Path, required=True)
    a.add_argument("--label", default=os.environ.get("TRIAGE_LABEL") or "possible-duplicate")
    a.add_argument("--kinds", default=os.environ.get("TRIAGE_KINDS") or "duplicate")
    a.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN", "")
    try:
        if args.cmd == "apply":
            run_id = os.environ.get("GITHUB_RUN_ID", "")
            n = apply(
                GitHub(token, args.repo),
                json.loads(args.plan.read_text(encoding="utf-8")),
                label=args.label,
                kinds={k.strip() for k in args.kinds.split(",")},
                run_url=f"https://github.com/{args.repo}/actions/runs/{run_id}" if run_id.isdigit() else "",
                dry_run=args.dry_run,
            )
            print(f"apply: {n} group(s)" + (" (dry run)" if args.dry_run else ""))
            return 0
        if args.snapshot:
            snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
            result = analyse(snapshot, args)
        else:
            gh = GitHub(token, args.repo)
            snapshot = fetch(gh)

            def read_hunks(number: int) -> dict:
                got = hunks_of(gh.rest("GET", f"/pulls/{number}/files?per_page=100") or [])
                snapshot["patches"][str(number)] = got
                return got

            result = analyse(snapshot, args, read_hunks)
            print(f"{gh.calls} API requests", file=sys.stderr)
        if args.save_snapshot:
            args.save_snapshot.write_text(json.dumps(snapshot), encoding="utf-8")
    except (GitHubError, ValueError, KeyError, OSError) as exc:
        print(f"pr_triage: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    result["generated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    text = render(result)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    if args.plan:
        groups = [{"kind": c["kind"], "prs": c["prs"]} for c in result["clusters"]]
        args.plan.write_text(json.dumps({"schema": SCHEMA, "clusters": groups}) + "\n", encoding="utf-8")
    if args.md:
        args.md.write_text(text, encoding="utf-8")
    else:
        print(text)
    dup = sum(1 for c in result["clusters"] if c["kind"] == "duplicate")
    print(f"report: {len(result['clusters'])} group(s), {dup} likely duplicate(s)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
