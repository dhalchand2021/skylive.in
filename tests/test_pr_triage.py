"""scripts/pr_triage.py: which open pull requests it groups and why, that
contributor text stays inert, and that the write path is idempotent and
reads numbers only. Offline: the GitHub API is a fake `send`."""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pr_triage.py"
WORKFLOW = ROOT / ".github" / "workflows" / "pr-triage.yml"
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def triage():
    spec = importlib.util.spec_from_file_location("pr_triage", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["pr_triage"] = mod  # dataclasses look the module up by name
    spec.loader.exec_module(mod)
    yield mod
    sys.modules.pop("pr_triage", None)


def node(number, title, body="", author="ana", files=("src/a.py",), closing=(), cited=(), labels=()):
    """One pull request as the GraphQL query returns it. `cited`: (number, "Issue" or "PullRequest")."""
    events = [{"isCrossRepository": False, "source": {"__typename": kind, "number": n}} for n, kind in cited]
    return {
        "number": number,
        "title": title,
        "body": body,
        "createdAt": f"2026-12-{number % 20 + 1:02d}T10:00:00Z",
        "isDraft": False,
        "additions": number,
        "deletions": 1,
        "changedFiles": len(files),
        "mergeable": "MERGEABLE",
        "reviewDecision": "REVIEW_REQUIRED",
        "author": {"login": author},
        "labels": {"nodes": [{"name": name} for name in labels]},
        "files": {"nodes": [{"path": path} for path in files]},
        "closingIssuesReferences": {"nodes": [{"number": n} for n in closing]},
        "reviews": {"totalCount": 0},
        "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]},
        "timelineItems": {"nodes": events},
    }


def options(triage, **changes):
    base = dict(
        files=triage.FILES_JACCARD,
        titles=triage.TITLE_JACCARD,
        max_fanout=triage.MAX_FANOUT,
        rare_file=triage.RARE_FILE,
        max_group=triage.MAX_GROUP,
        max_patches=triage.MAX_PATCHES,
        skip_label="not-duplicate",
    )
    return argparse.Namespace(**{**base, **changes})


def run(triage, nodes, issues=None, patches=None, **changes):
    snapshot = {"repo": "o/r", "prs": nodes, "issues": issues or {}, "patches": patches or {}}
    return triage.analyse(snapshot, options(triage, **changes))


def groups(result):
    return [(c["kind"], c["prs"]) for c in result["clusters"]]


# ---------------------------------------------------------------- parsing
def test_references_split_closing_words_from_mentions(triage):
    body = "<!-- Fixes #999 -->\nFixes #12 and #13. Refs #40, see #41.\n```\ncolour #4285ff and #77\n```\n"
    assert triage.references("Keep the reason (#5)", body) == ({12, 13}, {5, 40, 41})


def test_a_title_is_compared_without_its_prefix_and_filler_words(triage):
    assert triage.title_words("fix(client): Keep the refusal reason (#928)") == {"refusal", "reason"}
    assert triage.title_words("[WIP] feat: add a read timeout") == {"read", "timeout"}


def test_hunks_keep_base_lines_and_only_function_headings(triage):
    patch = (
        "@@ -10,3 +10,4 @@ async def _run(self, task: str) -> RunResult:\n x\n@@ -40 +41,2 @@ class Brain(Base):\n y"
    )
    files = [{"filename": "src/loop.py", "patch": patch}, {"filename": "README.md", "patch": patch}]
    assert triage.hunks_of(files) == {
        "src/loop.py": [[10, 12, "async def _run(self, task: str) -> RunResult:"], [40, 40, ""]]
    }


# ---------------------------------------------------------------- grouping
def test_two_pull_requests_that_close_the_same_issue_are_likely_duplicates(triage):
    result = run(
        triage,
        [
            node(1, "Keep the refusal reason", "Fixes #928", files=("src/a.py",)),
            node(2, "Name the refused line", author="bo", files=("app/B.swift",), closing=(928,)),
            node(3, "Something else", "Fixes #7", files=("src/c.py",)),
        ],
    )
    assert groups(result) == [("duplicate", [1, 2])]
    assert result["clusters"][0]["pairs"] == [{"a": 1, "b": 2, "why": "both close #928"}]


def test_the_same_files_under_similar_titles_are_likely_duplicates(triage):
    shared = ("src/providers/_http.py", "tests/test_providers.py", "README.md", "clients/Cargo.lock")
    result = run(
        triage,
        [
            node(1, "Make the provider read timeout configurable", files=shared),
            node(2, "fix: configurable provider read timeout", author="bo", files=shared[:2]),
            node(3, "Make the capture ring larger", author="cy", files=shared[:2]),  # same files, another subject
            node(4, "Make the provider read timeout configurable", author="di", files=("README.md",)),  # no code
        ],
    )
    assert groups(result) == [("duplicate", [1, 2])]


def test_a_mention_and_a_rarely_changed_file_make_an_overlap(triage):
    nodes = [
        node(1236, "Make the local Ollama read timeout configurable", "Tested with #1309.", files=("src/_http.py",)),
        node(1309, "fix: provider read timeout and cmd_id", author="bo", files=("src/_http.py", "src/session.py")),
        node(1400, "Unrelated", "Builds on #1236.", author="ana", files=("src/_http.py",)),  # the author's own stack
    ]
    assert groups(run(triage, nodes)) == [("overlap", [1236, 1309])]
    # A file many open pull requests change is no evidence without a shared function.
    assert groups(run(triage, nodes, rare_file=1)) == []


def test_an_issue_that_names_both_and_the_same_function_make_an_overlap(triage):
    hot = [node(n, f"Topic{n}", author=f"u{n}", files=("src/loop.py",)) for n in range(500, 530)]
    nodes = [
        node(408, "Report inconclusive screen checks", files=("src/loop.py",), cited=[(1297, "Issue")]),
        node(936, "Report a stuck task", author="bo", files=("src/loop.py",), cited=[(1297, "Issue")]),
        *hot,
    ]
    run_fn = "async def _run(self, task: str) -> RunResult:"
    same = {"408": {"src/loop.py": [[10, 12, run_fn]]}, "936": {"src/loop.py": [[900, 905, run_fn]]}}
    assert groups(run(triage, nodes, patches=same)) == [("overlap", [408, 936])]
    other = {"408": {"src/loop.py": [[10, 12, run_fn]]}, "936": {"src/loop.py": [[900, 905, "def other(self):"]]}}
    assert groups(run(triage, nodes, patches=other)) == []


def test_two_issues_that_name_each_other_join_their_pull_requests(triage):
    nodes = [
        node(250, "Keep step errors", "Closes #214", files=("app/Tests.swift",), cited=[(1297, "Issue")]),
        node(949, "Name the refused line", "Fixes #928", author="bo", files=("app/Tests.swift",)),
    ]
    issues = {"928": [{"isCrossRepository": False, "source": {"__typename": "Issue", "number": 1297}}]}
    result = run(triage, nodes, issues=issues)
    assert groups(result) == [("overlap", [250, 949])]
    assert result["clusters"][0]["pairs"][0]["why"].startswith("linked by issues #928 and #1297; same code: ")
    assert groups(run(triage, nodes)) == []  # without the issue's own references there is no link


def test_a_tracker_issue_joins_nothing(triage):
    nodes = [node(n, f"Subject{n}", "Refs #63", author=f"u{n}", files=("src/rare.py",)) for n in range(1, 6)]
    assert groups(run(triage, nodes, issues={"63": []}, max_fanout=4)) == []
    assert groups(run(triage, nodes, issues={"63": []}, max_fanout=5)) == [("overlap", [1, 2, 3, 4, 5])]
    assert groups(run(triage, nodes, max_fanout=5)) == []  # #63 is not known to be an issue


def test_a_weak_link_does_not_chain_groups_and_is_kept_as_left_over(triage):
    nodes = [
        node(1, "One", "Fixes #10"),
        node(2, "Two", "Fixes #10", author="bo"),
        node(3, "Three", "Fixes #10", author="cy"),
        node(4, "Four", "See #3.", author="di", files=("src/rare.py", "src/a.py")),
    ]
    result = run(triage, nodes)
    assert groups(result) == [("duplicate", [1, 2, 3])]
    assert [(p["a"], p["b"]) for p in result["left_over"]] == [(3, 4)]
    assert "- also: #3 and [#4](https://github.com/o/r/pull/4)" in triage.render(result, NOW)


def test_bots_and_the_skip_label_are_left_out(triage):
    nodes = [
        node(1, "Bump x", "Fixes #9", author="dependabot"),
        node(2, "Bump x", "Fixes #9", author="bo"),
        node(3, "Bump x", "Fixes #9", author="cy", labels=("not-duplicate",)),
    ]
    assert groups(run(triage, nodes)) == []


def test_pairs_in_a_group_that_change_the_same_lines_are_flagged(triage):
    nodes = [node(1, "One", "Fixes #10"), node(2, "Two", "Fixes #10", author="bo")]
    patches = {"1": {"src/a.py": [[10, 20, ""]]}, "2": {"src/a.py": [[18, 30, ""]], "src/b.py": [[1, 2, ""]]}}
    assert run(triage, nodes, patches=patches)["clusters"][0]["same_lines"] == [
        {"a": 1, "b": 2, "where": ["src/a.py:18-20"]}
    ]


# ---------------------------------------------------------------- report
def test_contributor_text_is_inert_in_the_report(triage):
    title = "Fix `x` | [click](https://evil.example) @maintainer <img src=x> #1 **now**\nsecond line"
    result = run(triage, [node(1, title, "Fixes #10"), node(2, "Two", "Fixes #10", author="bo")])
    report = triage.render(result, NOW)
    row = next(line for line in report.splitlines() if line.startswith("| [#1]"))
    cell = row.split(" | ")[1]
    assert not re.search(r"(?<!\\)[`*\[\]]|[<>@|]|(?<!&)#", cell), cell
    assert "second line" in cell
    assert "**1 group(s) with 2 pull requests**" in report
    assert "Facts for the choice: oldest #1; smallest #1;" in report


# ---------------------------------------------------------------- GitHub
class FakeGitHub:
    """Records every request; answers comments from `comments`."""

    def __init__(self):
        self.requests: list[tuple[str, str, dict | None]] = []
        self.comments: dict[int, list[dict]] = {}

    def send(self, method, url, payload):
        self.requests.append((method, url.removeprefix("https://api.github.com"), payload))
        m = re.search(r"/issues/(\d+)/comments", url)
        if method == "GET" and m:
            return 200, json.dumps(self.comments.get(int(m[1]), [])).encode()
        if method == "POST" and m:
            new = {"id": 7000 + len(self.requests), "body": payload["body"], "user": {"type": "Bot"}}
            self.comments.setdefault(int(m[1]), []).append(new)
        m = re.search(r"/issues/comments/(\d+)$", url)
        if method == "PATCH" and m:
            for rows in self.comments.values():
                for row in rows:
                    if row["id"] == int(m[1]):
                        row["body"] = payload["body"]
        return 200, b"{}"

    def writes(self):
        return [(method, path) for method, path, _ in self.requests if method != "GET"]


PLAN = {
    "schema": 1,
    "clusters": [{"kind": "duplicate", "prs": [949, 250]}, {"kind": "overlap", "prs": [408, 936]}],
}


def test_apply_labels_each_pull_request_and_comments_once_on_the_oldest(triage):
    fake = FakeGitHub()
    gh = triage.GitHub("t", "o/r", send=fake.send)
    said: list[str] = []
    assert triage.apply(gh, PLAN, label="possible-duplicate", kinds={"duplicate"}, run_url="U", out=said.append) == 1
    assert fake.writes() == [
        ("POST", "/repos/o/r/issues/250/labels"),
        ("POST", "/repos/o/r/issues/949/labels"),
        ("POST", "/repos/o/r/issues/250/comments"),
    ]
    body = fake.comments[250][0]["body"]
    assert body.startswith(triage.MARKER) and "#949" in body and body.endswith("Report: U")
    # A second run, another day: the labels again (no-ops on GitHub), no new comment, no edit.
    fake.requests.clear()
    triage.apply(gh, PLAN, label="possible-duplicate", kinds={"duplicate"}, run_url="V", out=said.append)
    assert fake.writes() == [("POST", "/repos/o/r/issues/250/labels"), ("POST", "/repos/o/r/issues/949/labels")]
    assert said[-1] == "comment on #250: unchanged"
    # The group changed: the same comment is edited, never a second one.
    fake.requests.clear()
    grown = {"schema": 1, "clusters": [{"kind": "duplicate", "prs": [250, 949, 1000]}]}
    triage.apply(gh, grown, label="possible-duplicate", kinds={"duplicate"}, out=said.append)
    assert [w for w in fake.writes() if "comments" in w[1]] == [
        ("PATCH", f"/repos/o/r/issues/comments/{fake.comments[250][0]['id']}")
    ]
    assert len(fake.comments[250]) == 1 and "#949, #1000" in fake.comments[250][0]["body"]


def test_apply_leaves_other_peoples_comments_alone_and_dry_run_writes_nothing(triage):
    fake = FakeGitHub()
    fake.comments[250] = [{"id": 1, "body": triage.MARKER + " pasted by a person", "user": {"type": "User"}}]
    gh = triage.GitHub("t", "o/r", send=fake.send)
    triage.apply(gh, PLAN, label="x", kinds={"duplicate", "overlap"}, dry_run=True, out=lambda _line: None)
    assert fake.writes() == []
    triage.apply(gh, PLAN, label="x", kinds={"duplicate"}, out=lambda _line: None)
    assert ("POST", "/repos/o/r/issues/250/comments") in fake.writes()
    assert fake.comments[250][0]["body"].endswith("pasted by a person")


@pytest.mark.parametrize(
    "plan",
    [
        [],
        {"schema": 2, "clusters": []},
        {"schema": 1, "clusters": [{"kind": "duplicate", "prs": [1]}]},
        {"schema": 1, "clusters": [{"kind": "duplicate", "prs": [1, "2"]}]},
        {"schema": 1, "clusters": [{"kind": "duplicate", "prs": [1, True]}]},
        {"schema": 1, "clusters": [{"kind": "duplicate", "prs": [1, -2]}]},
        {"schema": 1, "clusters": [{"kind": "close", "prs": [1, 2]}]},
        {"schema": 1, "clusters": [{"kind": "duplicate", "prs": list(range(1, 60))}]},
    ],
)
def test_apply_refuses_a_plan_of_another_shape(triage, plan):
    fake = FakeGitHub()
    with pytest.raises(ValueError):
        triage.apply(triage.GitHub("t", "o/r", send=fake.send), plan, label="x", kinds={"duplicate"})
    assert fake.requests == []


def test_apply_refuses_a_label_that_is_not_a_plain_name(triage):
    fake = FakeGitHub()
    with pytest.raises(ValueError):
        triage.apply(triage.GitHub("t", "o/r", send=fake.send), PLAN, label="x\ny", kinds={"duplicate"})
    assert fake.requests == []


def test_the_report_only_reads(triage, tmp_path, monkeypatch):
    """`report` end to end against a fake API: queries and GETs only, the
    token never printed, and a plan with numbers and nothing else."""
    seen: list[tuple[str, str]] = []
    nodes = [
        node(1, "One", "Fixes #10. See #2.", files=("src/a.py",)),
        node(2, "Two @someone", "Fixes #10", author="bo", files=("src/a.py",)),
    ]

    def send(self, method, url, payload):
        seen.append((method, url.removeprefix("https://api.github.com")))
        if url.endswith("/graphql") and "pullRequests(" in payload["query"]:
            page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}
            return 200, json.dumps({"data": {"repository": {"pullRequests": page}}}).encode()
        if url.endswith("/graphql"):
            issue = {"__typename": "Issue", "timelineItems": {"nodes": []}}
            return 200, json.dumps({"data": {"repository": {"n10": issue}}}).encode()
        return 200, json.dumps([{"filename": "src/a.py", "patch": "@@ -1,2 +1,2 @@ def f(x):\n-a\n+b"}]).encode()

    monkeypatch.setattr(triage.GitHub, "_send", send)
    monkeypatch.setenv("GITHUB_TOKEN", "sekrit-token")
    md, plan = tmp_path / "report.md", tmp_path / "plan.json"
    assert triage.main(["report", "--repo", "o/r", "--md", str(md), "--plan", str(plan)]) == 0
    assert {method for method, _ in seen} <= {"GET", "POST"}
    assert {path for method, path in seen if method == "POST"} == {"/graphql"}
    assert ("GET", "/repos/o/r/pulls/1/files?per_page=100") in seen
    assert json.loads(plan.read_text()) == {"schema": 1, "clusters": [{"kind": "duplicate", "prs": [1, 2]}]}
    assert "sekrit" not in md.read_text() + plan.read_text()
    assert "change the same lines: src/a.py:1-2" in md.read_text()


def test_a_failed_request_names_the_path_and_never_the_token(triage, capsys, monkeypatch):
    monkeypatch.setattr(triage.GitHub, "_send", lambda self, method, url, payload: (403, b'{"message": "no"}'))
    monkeypatch.setenv("GITHUB_TOKEN", "sekrit-token")
    assert triage.main(["report", "--repo", "o/r"]) == 1
    err = capsys.readouterr().err
    assert "POST /graphql: HTTP 403" in err and "sekrit" not in err
    assert triage.main(["report", "--repo", "o/r; rm -rf /"]) == 1


# ---------------------------------------------------------------- workflow
@pytest.mark.skipif(not WORKFLOW.exists(), reason="needs .github/workflows/pr-triage.yml")
def test_the_workflow_never_runs_on_pull_request_events_and_writes_only_when_asked():
    text = "\n".join(line for line in WORKFLOW.read_text().splitlines() if not line.strip().startswith("#"))
    triggers = re.search(r"^on:\n((?:  .*\n)+)", text, re.M)[1]
    assert re.findall(r"^  (\w+):", triggers, re.M) == ["schedule", "workflow_dispatch"]
    assert "pull_request" not in text
    report, write = text.split("\n  write:\n")
    assert "write" not in report.split("jobs:")[1].replace("--plan", "")  # the read job holds no write permission
    assert "if: vars.TRIAGE_WRITE == '1' && " in write
    # Another repository can be read, never written to.
    target = "(inputs.repo || vars.TRIAGE_REPO || github.repository)"
    assert f"TRIAGE_REPO: ${{{{ {target[1:-1]} }}}}" in report and '--repo "$TRIAGE_REPO"' in report
    assert f"&& {target} == github.repository\n" in write
    assert '--repo "$GITHUB_REPOSITORY"' in write and "TRIAGE_REPO" not in write.split("steps:")[1]
    assert re.findall(r"^      (\S+): write", write, re.M) == ["pull-requests", "issues"]
    # No expression in any `run:` block: values reach the script through env.
    for block in re.findall(r"run: \|\n((?:          .*\n?)+)|run: (.*)", text):
        assert "${{" not in "".join(block)
