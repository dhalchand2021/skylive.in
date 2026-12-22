"""The open pull request tidier (scripts/ci/pr_tidy.py): its rules, its write cap, and its dry run."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("pr_tidy", ROOT / "scripts" / "ci" / "pr_tidy.py")
pr_tidy = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = pr_tidy  # its dataclasses look the module up
spec.loader.exec_module(pr_tidy)

NOW = datetime(2027, 1, 20, 12, 0, tzinfo=timezone.utc)
REPO = "owner/repo"
FILLED = "## What and why\nA real reason for this change.\n## How it was tested\nRan make ci on Linux and macOS.\n"


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat().replace("+00:00", "Z")


def node(
    number,
    *,
    created=30,
    body=FILLED,
    draft=False,
    association="CONTRIBUTOR",
    mergeable="MERGEABLE",
    labels=(),
    comments=(),
    labeled=(),
    login="someone",
    typename="User",
):
    return {
        "number": number,
        "createdAt": ago(created),
        "isDraft": draft,
        "body": body,
        "mergeable": mergeable,
        "authorAssociation": association,
        "headRefOid": "0" * 40,
        "author": {"__typename": typename, "login": login},
        "labels": {"nodes": [{"name": n} for n in labels]},
        "comments": {"nodes": [{"createdAt": ago(d), "body": b, "author": {"login": who}} for who, b, d in comments]},
        "timelineItems": {"nodes": [{"createdAt": ago(d), "label": {"name": n}} for n, d in labeled]},
    }


def reminder(rule, days):
    return ("github-actions", f"{pr_tidy.mark(rule)}\nplease", days)


class Fake:
    """GitHub in memory: GraphQL pages of pull requests; every other call is recorded."""

    def __init__(self, nodes, page=2):
        self.pages = [nodes[i : i + page] for i in range(0, len(nodes), page)] or [[]]
        self.calls = []

    def __call__(self, req):
        payload = json.loads(req.data) if req.data else None
        self.calls.append((req.get_method(), req.full_url, payload))
        if req.full_url == pr_tidy.GRAPHQL:
            i = int(payload["variables"]["after"] or 0)
            conn = {
                "nodes": self.pages[i],
                "pageInfo": {"hasNextPage": i + 1 < len(self.pages), "endCursor": str(i + 1)},
            }
            return json.dumps({"data": {"rateLimit": {"cost": 1}, "repository": {"pullRequests": conn}}}).encode()
        return b"{}"

    def writes(self):
        return [
            (m, re.sub(r"^.*/repos/owner/repo", "", u), p)
            for m, u, p in self.calls
            if m != "GET" and u != pr_tidy.GRAPHQL
        ]


@pytest.fixture
def live():
    """Write mode."""

    def run(nodes, cap=pr_tidy.MAX_WRITES, **kw):
        fake = Fake(nodes)
        report = pr_tidy.tidy(pr_tidy.GitHub("", True, fake), REPO, NOW, cap=cap, **kw)
        return report, fake.writes()

    return run


# ---------------------------------------------------------------- needs-info
def test_an_empty_description_gets_one_reminder_and_the_label(live):
    report, w = live([node(1, body="")])
    assert [(m, u) for m, u, _ in w] == [("POST", "/issues/1/comments"), ("POST", "/issues/1/labels")]
    assert pr_tidy.mark("needs-info") in w[0][2]["body"]
    assert '"What and why" and "How it was tested"' in w[0][2]["body"]
    assert w[1][2] == {"labels": ["needs-info"]}
    assert report.used == 2


def test_still_empty_after_the_grace_days_is_closed(live):
    labeled = [("needs-info", 8)]
    _, w = live([node(1, body="", labels=["needs-info"], comments=[reminder("needs-info", 8)], labeled=labeled)])
    assert [(m, u) for m, u, _ in w] == [("POST", "/issues/1/comments"), ("PATCH", "/pulls/1")]
    assert w[1][2] == {"state": "closed"}
    assert "only a maintainer can reopen" in w[0][2]["body"]


def test_within_the_grace_days_nothing_is_written(live):
    labeled = [("needs-info", 3)]
    report, w = live([node(1, body="", labels=["needs-info"], comments=[reminder("needs-info", 3)], labeled=labeled)])
    assert w == []
    assert report.planned[("wait", "needs-info")] == 1


def test_filled_in_the_label_goes(live):
    _, w = live([node(1, labels=["needs-info"], comments=[reminder("needs-info", 3)], labeled=[("needs-info", 3)])])
    assert w == [("DELETE", "/issues/1/labels/needs-info", None)]


def test_a_label_put_by_hand_gets_a_reminder_before_any_close(live):
    old = [reminder("needs-info", 40)]  # from an earlier round, before the label was put back
    _, w = live([node(1, body="", labels=["needs-info"], comments=old, labeled=[("needs-info", 10)])])
    assert [(m, u) for m, u, _ in w] == [("POST", "/issues/1/comments"), ("POST", "/issues/1/labels")]


def test_a_stranger_cannot_fake_our_reminder(live):
    fake = ("someone", pr_tidy.mark("needs-info"), 30)
    _, w = live([node(1, body="", labels=["needs-info"], comments=[fake], labeled=[("needs-info", 30)])])
    assert ("PATCH", "/pulls/1") not in [(m, u) for m, u, _ in w]


def test_a_label_that_did_not_stick_is_put_back_without_a_second_reminder(live):
    _, w = live([node(1, body="", comments=[reminder("needs-info", 0.1)])])
    assert w == [("POST", "/issues/1/labels", {"labels": ["needs-info"]})]


# ---------------------------------------------------------------- needs-rebase
def test_a_conflict_gets_a_reminder_then_a_close_after_14_days(live):
    _, w = live([node(1, mergeable="CONFLICTING")])
    assert w[1][2] == {"labels": ["needs-rebase"]}
    late = node(1, mergeable="CONFLICTING", labels=["needs-rebase"], comments=[reminder("needs-rebase", 13)])
    assert live([late])[1] == []
    late = node(1, mergeable="CONFLICTING", labels=["needs-rebase"], comments=[reminder("needs-rebase", 15)])
    assert ("PATCH", "/pulls/1") in [(m, u) for m, u, _ in live([late])[1]]


def test_resolved_the_rebase_label_goes_and_unknown_waits(live):
    ok = node(1, labels=["needs-rebase"], comments=[reminder("needs-rebase", 2)])
    assert live([ok])[1] == [("DELETE", "/issues/1/labels/needs-rebase", None)]
    unknown = node(2, mergeable="UNKNOWN", labels=["needs-rebase"], comments=[reminder("needs-rebase", 20)])
    report, w = live([unknown])
    assert w == [] and report.unknown == 1


def test_both_rules_share_one_comment(live):
    _, w = live([node(1, body="", mergeable="CONFLICTING")])
    assert [(m, u) for m, u, _ in w] == [("POST", "/issues/1/comments"), ("POST", "/issues/1/labels")]
    assert pr_tidy.mark("needs-info") in w[0][2]["body"] and pr_tidy.mark("needs-rebase") in w[0][2]["body"]
    assert w[1][2] == {"labels": ["needs-info", "needs-rebase"]}


# ---------------------------------------------------------------- left alone
@pytest.mark.parametrize(
    "kw",
    [
        {"draft": True},
        {"association": "OWNER"},
        {"association": "MEMBER"},
        {"association": "COLLABORATOR"},
        {"typename": "Bot", "login": "renovate"},
        {"login": "dependabot[bot]"},
        {"labels": ["keep-open"]},
    ],
)
def test_left_alone(live, kw):
    report, w = live([node(1, body="", mergeable="CONFLICTING", **kw)])
    assert w == [] and sum(report.skipped.values()) == 1


# ---------------------------------------------------------------- the cap
def test_the_cap_takes_the_oldest_first_and_label_removals_before_reminders(live):
    nodes = [node(n, body="", created=100 - n) for n in range(1, 31)]
    nodes.append(node(99, created=1, labels=["needs-info"], comments=[reminder("needs-info", 2)]))
    report, w = live(nodes, cap=7)
    assert w[0] == ("DELETE", "/issues/99/labels/needs-info", None)
    assert [u for _, u, _ in w[1:]] == [
        "/issues/1/comments",
        "/issues/1/labels",
        "/issues/2/comments",
        "/issues/2/labels",
        "/issues/3/comments",
        "/issues/3/labels",
    ]
    assert report.used == 7 and report.later == 27


def test_pages_are_followed(live):
    report, _ = live([node(n) for n in range(1, 8)])
    assert report.read == 7


# ---------------------------------------------------------------- the dry run
@pytest.mark.parametrize("method", ["POST", "PATCH", "PUT", "DELETE"])
def test_the_dry_run_client_refuses_every_rest_write(method):
    fake = Fake([])
    gh = pr_tidy.GitHub("", False, fake)
    with pytest.raises(pr_tidy.Refused):
        gh.call(method, f"{pr_tidy.API}/repos/owner/repo/issues/1/comments", {"body": "x"})
    assert fake.calls == []


@pytest.mark.parametrize(
    "doc",
    [
        'mutation { closePullRequest(input: {pullRequestId: "x"}) { clientMutationId } }',
        "query { a } MUTATION { b }",
    ],
)
def test_the_dry_run_client_refuses_any_graphql_mutation(doc):
    fake = Fake([])
    with pytest.raises(pr_tidy.Refused):
        pr_tidy.GitHub("", False, fake).graphql(doc, {})
    with pytest.raises(pr_tidy.Refused):
        pr_tidy.GitHub("", False, fake).call("POST", pr_tidy.GRAPHQL, {"query": "query { a }", "extensions": {}})
    assert fake.calls == []


def test_a_dry_run_reads_plans_and_sends_no_write():
    fake = Fake([node(1, body=""), node(2, mergeable="CONFLICTING"), node(3)])
    report = pr_tidy.tidy(pr_tidy.GitHub("", False, fake), REPO, NOW)
    assert {m for m, _, _ in fake.calls} == {"POST"} and {u for _, u, _ in fake.calls} == {pr_tidy.GRAPHQL}
    assert all("mutation" not in p["query"] for _, _, p in fake.calls)
    assert [n for n, _ in report.done] == [1, 2] and report.used == 4
    assert "dry run" in report.markdown()


def test_messages_are_final():
    assert not pr_tidy.drafts()


def test_drafts_are_never_written(monkeypatch, capsys):
    monkeypatch.setitem(pr_tidy.REMIND, pr_tidy.INFO, "[DRAFT] " + pr_tidy.REMIND[pr_tidy.INFO])
    monkeypatch.setenv("PR_TIDY", "on")
    monkeypatch.setattr(pr_tidy, "urlopen", lambda req: pytest.fail("no request while the messages are drafts"))
    assert pr_tidy.main(["--repo", REPO]) == 1
    assert "drafts" in capsys.readouterr().out
    fake = Fake([node(1, body="")])
    with pytest.raises(SystemExit):
        pr_tidy.tidy(pr_tidy.GitHub("", True, fake), REPO, NOW)
    assert fake.calls == []


def test_a_404_on_a_label_removal_is_fine(live, monkeypatch):
    def gone(req):
        if req.get_method() == "DELETE":
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return Fake([node(1, labels=["needs-info"])])(req)

    gh = pr_tidy.GitHub("", True, gone)
    report = pr_tidy.tidy(gh, REPO, NOW)
    assert report.used == 1


# ---------------------------------------------------------------- already in main (git)
def git(cwd, *args):
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t"}
    env |= {"GIT_COMMITTER_EMAIL": "t@example.com", "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(cwd)}
    out = subprocess.run(["git", *args], cwd=cwd, env={**os.environ, **env}, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def git_version():
    if not shutil.which("git"):
        return (0, 0)
    m = re.search(r"(\d+)\.(\d+)", subprocess.run(["git", "--version"], capture_output=True, text=True).stdout)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


needs_git = pytest.mark.skipif(git_version() < (2, 38), reason="git merge-tree --write-tree needs git 2.38")


@pytest.fixture
def upstream(tmp_path):
    """A repository with main and three pull requests: 1 already in main, 2 new, 3 in conflict."""
    up = tmp_path / "up"
    up.mkdir()
    git(up, "init", "-q", "-b", "main")
    (up / "a.txt").write_text("one\n", encoding="utf-8")
    git(up, "add", "a.txt")
    git(up, "commit", "-q", "-m", "base")
    base = git(up, "rev-parse", "HEAD")

    def branch(n, path, text):
        git(up, "checkout", "-q", "-B", f"pr{n}", base)
        (up / path).write_text(text, encoding="utf-8")
        git(up, "add", path)
        git(up, "commit", "-q", "-m", f"pr {n}")
        git(up, "update-ref", f"refs/pull/{n}/head", "HEAD")

    branch(1, "b.txt", "ported\n")
    branch(2, "c.txt", "new\n")
    branch(3, "a.txt", "theirs\n")
    git(up, "checkout", "-q", "main")
    (up / "b.txt").write_text("ported\n", encoding="utf-8")  # pull request 1, ported by hand
    (up / "a.txt").write_text("ours\n", encoding="utf-8")  # and a change that conflicts with 3
    git(up, "add", "a.txt", "b.txt")
    git(up, "commit", "-q", "-m", "port #1")
    work = tmp_path / "work"
    git(tmp_path, "clone", "-q", str(up), str(work))
    return work


@needs_git
def test_git_check_tells_in_main_new_and_conflict(upstream):
    assert pr_tidy.git_check(str(upstream), [1, 2, 3, 4]) == {1: True, 2: False, 3: None}
    assert git(upstream, "for-each-ref", "--format=%(refname)", "refs/tidy/") == "\n".join(
        f"refs/tidy/pull/{n}" for n in (1, 2, 3)
    )
    assert not (upstream / "c.txt").exists()  # nothing was checked out


@needs_git
def test_already_in_main_is_closed_with_thanks_and_git_decides_conflicts(live, upstream):
    nodes = [node(1), node(2, mergeable="CONFLICTING"), node(3, mergeable="UNKNOWN")]  # git wins on 2 and 3
    report, w = live(nodes, git_dir=str(upstream))
    assert [(m, u) for m, u, _ in w] == [
        ("POST", "/issues/1/comments"),
        ("PATCH", "/pulls/1"),
        ("POST", "/issues/3/comments"),
        ("POST", "/issues/3/labels"),
    ]
    assert "Thank you" in w[0][2]["body"] and pr_tidy.mark("closed-already-in-main") in w[0][2]["body"]
    assert w[3][2] == {"labels": ["needs-rebase"]}
    assert report.git == "1 of 3 merged in memory"
