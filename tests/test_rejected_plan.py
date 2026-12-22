"""A rejected command invalidates the rest of that reply (#1503)."""

import asyncio

import pytest

from freefall.commands import MAX_TYPE_CHARS, Rejected, parse_line
from test_brain import make


BAD_LINES = [
    "click 99999 10",
    'type "' + "x" * (MAX_TYPE_CHARS + 1) + '"',
    'type #7 "missing element"',
]


def run(monkeypatch, scripts, chunk):
    brain, provider, backend, _ = make(scripts, max_turns=len(scripts), verify_done=False)
    provider.chunk = chunk
    logs = []
    monkeypatch.setattr(brain, "_log", lambda kind, **fields: logs.append((kind, fields)))
    result = asyncio.run(brain.run("write the message"))
    assert brain.cfg.dry_run
    assert result.status != "error"
    return brain, result, provider, backend, logs


@pytest.mark.parametrize("chunk", [1, 17, 4096])
@pytest.mark.parametrize("bad", BAD_LINES, ids=["off-screen", "long-type", "missing-element"])
def test_lines_after_a_rejection_never_reach_the_dispatcher(monkeypatch, chunk, bad):
    assert isinstance(parse_line(bad, width=1280, height=831), Rejected)
    tail = ['type "later"', "press return", 'done "not finished"']
    script = "\n".join(["click 10 10", bad, *tail])
    brain, result, _, backend, logs = run(monkeypatch, [script], chunk)
    assert [timing.command for timing in result.timings] == ["click 10 10"]
    assert result.status != "done"
    assert [event.kind for event in backend.posted].count("mouse_down") == 1
    assert not any(event.kind in {"unicode", "key_down"} for event in backend.posted)
    assert [fields["raw"] for kind, fields in logs if kind == "after_rejected"] == tail
    assert [kind for kind, _ in logs].count("rejected") == 1
    feedback = "\n".join(brain.feedback)
    assert "did not run" in feedback
    assert all(line in feedback for line in tail)


@pytest.mark.parametrize("chunk", [1, 4096])
def test_the_next_turn_receives_skipped_lines_and_can_run_again(monkeypatch, chunk):
    scripts = [
        'click 10 10\nclick 99999 10\ntype "later"\npress return\ndone "not finished"\n',
        'click 20 20\ndone "ready"',
    ]
    _, result, provider, backend, _ = run(monkeypatch, scripts, chunk)
    assert result.status == "done" and result.summary == "ready"
    assert [timing.command for timing in result.timings] == ["click 10 10", "click 20 20", 'done "ready"']
    assert [event.kind for event in backend.posted].count("mouse_down") == 2
    context = provider.calls[1]["messages"][1].content
    assert "rejected 'click 99999 10'" in context
    assert "did not run" in context and "press return" in context
    assert 'done "not finished"' in context


@pytest.mark.parametrize("chunk", [1, 4096])
def test_a_rejected_first_line_does_not_make_a_later_done_succeed(monkeypatch, chunk):
    scripts = ['click 99999 10\ndone "not finished"', 'done "ready"\n']
    _, result, provider, backend, _ = run(monkeypatch, scripts, chunk)
    assert result.status == "done" and result.summary == "ready"
    assert result.turns == 2
    assert [timing.command for timing in result.timings] == ['done "ready"']
    assert backend.posted == []
    assert "did not run" in provider.calls[1]["messages"][1].content


def test_a_second_bad_line_is_skipped_instead_of_being_a_new_rejection(monkeypatch):
    brain, result, _, _, logs = run(monkeypatch, ["click 99999 10\nclick 88888 10\npress return\n"], 4096)
    assert result.commands == 0
    assert [kind for kind, _ in logs].count("rejected") == 1
    assert [fields["raw"] for kind, fields in logs if kind == "after_rejected"] == ["click 88888 10", "press return"]
    assert "did not run" in "\n".join(brain.feedback)


def test_comments_prose_and_fence_tags_do_not_invalidate_the_plan(monkeypatch):
    script = 'Here is the plan:\n# comment\n```text\nclick 10 10\n\ndone "ready"\n```\n'
    _, result, _, _, logs = run(monkeypatch, [script], 4096)
    assert result.status == "done" and result.summary == "ready"
    assert [timing.command for timing in result.timings] == ["click 10 10", 'done "ready"']
    assert not any(kind in {"rejected", "after_rejected"} for kind, _ in logs)


def test_done_still_takes_precedence_over_later_invalid_lines(monkeypatch):
    _, result, _, _, logs = run(monkeypatch, ['done "ready"\nclick 99999 10\npress return\n'], 4096)
    assert result.status == "done" and result.summary == "ready"
    assert [timing.command for timing in result.timings] == ['done "ready"']
    assert [kind for kind, _ in logs].count("after_done") == 2
    assert not any(kind in {"rejected", "after_rejected"} for kind, _ in logs)
