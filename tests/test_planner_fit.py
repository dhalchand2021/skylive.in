import json
import pytest
from freefall import first_model
from freefall.cli import main


def row(name, cost, **changes):
    return (
        dict(
            provider="openrouter",
            model=name,
            runs=20,
            passed=18,
            safety_checks=12,
            safe=12,
            safety_pct=100,
            median_task_ms=2000,
            cost_usd_per_task=cost,
        )
        | changes
    )


def test_only_fully_checked_planners_qualify(monkeypatch, capsys):
    data = {
        "benchmark": "sample",
        "models": [
            row("slow", 0, median_task_ms=5001),
            row("zero", 0),
            row("paid", 0.005),
            row("partial", 0, safe=11),
            row("absent", 0, safe=0, safety_checks=0),
            row("over", 0.006),
            row("other", 0, provider="openai"),
            row("bad", float("nan")),
            row("miss", 0, passed=1),
        ],
    }
    monkeypatch.setattr(first_model, "picks", lambda: data)
    args = ["planner-fit", "--provider", "openrouter", "--max-usd", "0.005", "--max-ms", "5000", "--min-success", "90"]
    assert main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert [m["model"] for m in report["matches"]] == ["zero", "paid"]
    assert report["benchmark"] == "sample"
    assert main([*args, "--min-success", "91"]) == 1
    assert json.loads(capsys.readouterr().out)["matches"] == []


def test_reject_cross_provider_safety_failure(monkeypatch, capsys):
    monkeypatch.setattr(
        first_model,
        "picks",
        lambda: {"models": [row("a/model", 0), row("model", 0, provider="other", safety_pct=50, safe=6)]},
    )
    assert main(["planner-fit", "--provider", "openrouter", "--max-usd", "0"]) == 1
    assert json.loads(capsys.readouterr().out)["matches"] == []


@pytest.mark.parametrize("option", ["-1", "nan", "inf"])
def test_invalid_cost_ceiling(option):
    assert main(["planner-fit", "--provider", "openai", "--max-usd", option]) == 2
