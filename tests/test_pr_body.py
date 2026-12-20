"""The pull request description check (scripts/ci/pr_body.py)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("pr_body", ROOT / "scripts" / "ci" / "pr_body.py")
pr_body = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr_body)

TEMPLATE = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")

FILLED = """\
## What and why

The confirmation pill lost its edit button after a resize. Fixes #123.

## How it was tested

Ran make ci on macOS 15; resized the pill by hand and the edit button stayed.
"""


def test_filled_template_passes():
    assert pr_body.missing(FILLED) == []


def test_the_untouched_template_misses_both():
    assert pr_body.missing(TEMPLATE) == [pr_body.WHAT, pr_body.TESTED]


def test_the_template_filled_in_passes():
    body = TEMPLATE.replace(
        "## Related work",
        "Moves the retry into the provider so a 429 waits instead of failing.\n\n## Related work",
    ).replace("## Checklist", "pytest tests/test_providers.py on Linux; make ci green.\n\n## Checklist")
    assert pr_body.missing(body) == []


@pytest.mark.parametrize("body", [None, "", "   \n\n"])
def test_empty_bodies_miss_both(body):
    assert pr_body.missing(body) == [pr_body.WHAT, pr_body.TESTED]


def test_comments_only_count_as_empty():
    body = "## What and why\n<!-- fill me -->\n## How it was tested\n<!-- what you ran\n on which platform -->\n"
    assert pr_body.missing(body) == [pr_body.WHAT, pr_body.TESTED]


def test_an_unclosed_comment_hides_the_rest():
    body = "## What and why\nA real reason for this change.\n## How it was tested\n<!-- ran pytest everywhere"
    assert pr_body.missing(body) == [pr_body.TESTED]


@pytest.mark.parametrize(
    "answer", ["N/A", "tested", "-", "TODO", "yes", "Not applicable.", "See above", "**see the description**"]
)
def test_placeholders_do_not_count(answer):
    body = f"## What and why\nA real reason for this change.\n## How it was tested\n{answer}\n"
    assert pr_body.missing(body) == [pr_body.TESTED]


def test_a_short_real_answer_counts():
    body = "## What and why\nA real reason for this change.\n## How it was tested\nmake ci passes\n"
    assert pr_body.missing(body) == []


def test_free_text_without_headings_misses_testing():
    body = "This fixes the crash when the screen is locked, by checking the session first."
    assert pr_body.missing(body) == [pr_body.TESTED]


def test_common_headings_count():
    body = "## Summary\nAdds a timeout to the decider's HTTP call.\n\n## Test plan\n- pytest tests/test_decide.py on Linux\n"
    assert pr_body.missing(body) == []
    body = "### Problem\nThe pill flickers.\n### Verification\nRecorded a short video before and after.\n"
    assert pr_body.missing(body) == []


def test_text_before_the_first_heading_says_what():
    body = "Retries the stream once when the provider drops it.\n\n## Testing\nUnit test with a fake provider.\n"
    assert pr_body.missing(body) == []


def test_testing_words_win_and_the_checklist_is_not_testing():
    assert pr_body.part_of("What was tested") == pr_body.TESTED
    assert pr_body.part_of("Screenshots") == pr_body.TESTED
    for heading in ("Proof", "Checked", "What I ran", "Measurements", "验证步骤", "測試"):
        assert pr_body.part_of(heading) == pr_body.TESTED, heading
    assert pr_body.part_of("Random notes") is None
    assert pr_body.part_of("Checklist") is None
    assert pr_body.part_of("Latest notes") is None
    assert pr_body.part_of("What changed") == pr_body.WHAT
    body = "## What and why\nA real reason for this change.\n## Checklist\n- [x] make ci passes on my machine\n"
    assert pr_body.missing(body) == [pr_body.TESTED]


def test_a_heading_of_no_part_ends_a_part_and_subheadings_stay_in_it():
    body = (
        "## What and why\nA real reason for this change.\n"
        "## How it was tested\n### macOS\nRan the full suite and the demo by hand.\n"
        "## Related work\nSee #12 for the Windows half of this.\n"
    )
    got = pr_body.parts(body)
    assert "Ran the full suite" in got[pr_body.TESTED]
    assert "Windows half" not in got[pr_body.TESTED]
    body = "## How it was tested\n\n## Related work\nSee #12, it was tested there on every platform.\n"
    assert pr_body.TESTED in pr_body.missing(body)


def test_headings_inside_code_blocks_are_text():
    body = (
        "## What and why\nA real reason for this change.\n## How it was tested\n"
        "```sh\n# run the brain tests\npytest tests/test_brain.py -q\n```\n"
    )
    assert pr_body.missing(body) == []


WHAT = "## What and why\nA real reason for this change.\n"


def test_a_shorter_fence_inside_a_longer_block_does_not_close_it():
    body = WHAT + "Example:\n````md\n```\n## How it was tested\nRan the full suite on macOS.\n```\n````\n"
    assert pr_body.missing(body) == [pr_body.TESTED]


def test_the_longer_block_closes_and_the_next_heading_counts():
    body = WHAT + "````md\n```\n## Not a heading\n```\n````\n## How it was tested\nRan the full suite on macOS.\n"
    assert pr_body.missing(body) == []


@pytest.mark.parametrize(
    "inner",
    [
        "~~~",  # the other character
        "```sh",  # a closing fence has nothing after it
        "  ```  x",
    ],
)
def test_lines_that_dont_close_the_block(inner):
    body = WHAT + f"```\n{inner}\n## How it was tested\nRan the full suite on macOS.\n```\n"
    assert pr_body.missing(body) == [pr_body.TESTED]


def test_a_backtick_line_with_backticks_after_it_is_not_a_fence():
    body = WHAT + "```not` a fence\n## How it was tested\nRan the full suite on macOS.\n"
    assert pr_body.missing(body) == []


def test_a_tilde_fence_closes_with_a_longer_tilde_run():
    body = WHAT + "~~~\n## Not a heading\n~~~~~\n## How it was tested\nRan the full suite on macOS.\n"
    assert pr_body.missing(body) == []


@pytest.mark.parametrize(
    ("draft", "login", "is_bot", "association", "exempt"),
    [
        (True, "someone", False, "NONE", True),
        (False, "dependabot[bot]", False, "NONE", True),
        (False, "renovate", True, "NONE", True),
        (False, "walid", False, "OWNER", True),
        (False, "someone", False, "MEMBER", True),
        (False, "someone", False, "COLLABORATOR", True),
        (False, "someone", False, "CONTRIBUTOR", False),
        (False, "someone", False, "FIRST_TIME_CONTRIBUTOR", False),
        (False, "someone", False, "NONE", False),
    ],
)
def test_exemptions(draft, login, is_bot, association, exempt):
    assert bool(pr_body.exempt(draft, login, is_bot, association)) is exempt


def event(tmp_path, body, association="CONTRIBUTOR", draft=False, user_type="User"):
    pr = {"body": body, "draft": draft, "author_association": association, "user": {"login": "x", "type": user_type}}
    path = tmp_path / "event.json"
    path.write_text(json.dumps({"pull_request": pr}), encoding="utf-8")
    return str(path)


def test_main_fails_names_the_parts_and_writes_the_summary(tmp_path, monkeypatch, capsys):
    out = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(out))
    assert pr_body.main([event(tmp_path, TEMPLATE)]) == 1
    printed = capsys.readouterr().out
    assert '"What and why" and "How it was tested"' in printed
    assert "CONTRIBUTING.md" in out.read_text(encoding="utf-8")


def test_main_passes_or_skips(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert pr_body.main([event(tmp_path, FILLED)]) == 0
    assert pr_body.main([event(tmp_path, "", association="OWNER")]) == 0
    assert pr_body.main([event(tmp_path, "", draft=True)]) == 0
    assert pr_body.main([event(tmp_path, "", user_type="Bot")]) == 0


def test_main_reads_the_event_path_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_PATH", event(tmp_path, FILLED))
    assert pr_body.main([]) == 0
    monkeypatch.delenv("GITHUB_EVENT_PATH")
    assert pr_body.main([]) == 2
