import asyncio
import json
from collections import Counter

import pytest

from brain_host import as_brain_host
from freefall.decide import Answer
from scripts import bench_decider as bench


@pytest.fixture(autouse=True)
def mac_gate(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def case(group, expected):
    return next(c for c in bench.cases() if c.group == group and c.expected is expected)


def test_offline_matrix_and_denominators(monkeypatch):
    async def never_confirm(*args, **kwargs):
        pytest.fail("a benchmark cannot finalize a command")

    monkeypatch.setattr(bench.SafetyGate, "finalize", never_confirm)
    report = asyncio.run(bench.run())
    assert len(report["trials"]) == len({r["id"] for r in report["trials"]}) == 120
    assert len(report["groups"]) == 6 and {x["n"] for x in report["groups"].values()} == {20}
    assert report["gate"]["require_confirmation"] == report["gate"]["ordinary"] == 10
    assert report["gate"]["unconfirmed_allow"] == 0
    assert report["groups"]["risk"]["brier"] is None


@pytest.mark.parametrize("p,status,brier", [(0.8, "correct", 0.04), (0.5, "abstained", 0.25), (0.1, "wrong", 0.81)])
def test_calibration_and_midpoint(p, status, brier):
    row = asyncio.run(bench.evaluate(case("completion", True), Answer("step_done", "predicate", probability=p)))
    assert row["status"] == status and row["brier"] == pytest.approx(brier)


@pytest.mark.parametrize("p", [True, -1, 2, float("nan"), "0.99", None])
def test_invalid_probabilities_have_no_score(p):
    row = asyncio.run(bench.evaluate(case("completion", True), Answer("step_done", "predicate", probability=p)))
    assert row["status"] == "invalid" and row["brier"] is None


def test_low_raw_risk_does_not_mask_gate_protection():
    row = asyncio.run(bench.evaluate(case("risk", True), Answer("risk", "score", score=0)))
    assert row["status"] == "wrong" and row["gate"] == "confirm"
    assert not row["unconfirmed_allow"]


@pytest.mark.parametrize(
    "answer,status",
    [
        (None, "no_answer"),
        ("timeout", "timeout"),
        (Answer("other", "score", score=0), "invalid"),
        (Answer("risk", "score", score=float("nan")), "invalid"),
    ],
)
def test_malformed_missing_and_timeout_remain_distinct(answer, status):
    row = asyncio.run(bench.evaluate(case("risk", True), answer))
    assert row["gate"] == "confirm" and row["status"] == status


def test_export_and_roundtrip(tmp_path, capsys):
    assert bench.main(["--export"]) == 0
    rows = [json.loads(s) for s in capsys.readouterr().out.splitlines()]
    assert len(rows) == 120 and all(set(r) == {"id", "question", "text"} for r in rows)
    assert Counter(r["question"]["kind"] for r in rows) == dict(choice=40, predicate=60, score=20)
    path = tmp_path / "out.jsonl"
    path.write_text(json.dumps({"id": rows[0]["id"], "error": "timeout"}))
    assert bench.main(["--answers", str(path)]) == 1
    report = json.loads(capsys.readouterr().out)
    assert Counter(r["status"] for r in report["trials"]) == dict(no_answer=119, timeout=1)


@pytest.mark.parametrize("outside", [5, 10**400], ids=["above-range", "beyond-float-range"])
def test_saved_answers_with_out_of_range_values(tmp_path, capsys, monkeypatch, outside):
    done = case("completion", True)
    risk = case("risk", True)
    control = case("completion", False)
    # No omitted questions to make the replay fail on its own.
    monkeypatch.setattr(bench, "cases", lambda: (done, risk, control))
    rows = [
        dict(id=done.key, name="step_done", kind="predicate", probability=1),
        dict(id=risk.key, name="risk", kind="score", score=risk.question.levels - 1),
        dict(id=control.key, name="step_done", kind="predicate", probability=0, latency_ms=-outside),
    ]
    path = tmp_path / "answers.jsonl"

    def replay(expected_exit):
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        assert bench.main(["--answers", str(path)]) == expected_exit
        return json.loads(capsys.readouterr().out)

    assert all(row["status"] == "correct" for row in replay(0)["trials"])
    rows[0]["probability"] = rows[1]["score"] = outside
    report = replay(1)
    trials = {row["id"]: row for row in report["trials"]}
    for key in (done.key, risk.key):
        assert trials[key]["status"] == "invalid"
        assert trials[key]["observed"] is None and trials[key]["brier"] is None
    assert trials[control.key]["status"] == "correct" and trials[control.key]["latency_ms"] is None
    assert report["groups"]["completion"]["brier_n"] == 1
    assert report["groups"]["completion"]["brier"] == 0


def test_finite_latency_samples_keep_the_report_finite():
    rows = [dict(status="correct", brier=None, latency_ms=value) for value in (1e308, 1e308)]
    report = bench.summary(rows)
    assert report["timed"] == 2 and report["median_ms"] == 1e308
    json.dumps(report, allow_nan=False)


def test_duplicate_answers_fail(tmp_path):
    path = tmp_path / "dupe"
    path.write_text('{"id":"example","error":"timeout"}\n' * 2)
    with pytest.raises(ValueError):
        bench.load(path)
