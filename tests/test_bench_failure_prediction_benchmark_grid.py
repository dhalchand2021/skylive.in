"""Regression coverage for the default planner benchmark trial grid.

The report generator owns the canonical fixture grid. Keep this check separate
from the general feasibility loader so custom --input datasets remain flexible.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


bench_report = load_module("bench_report", ROOT / "scripts" / "bench_report.py")
prediction = load_module(
    "bench_failure_prediction_grid_test",
    ROOT / "scripts" / "bench_failure_prediction.py",
)


def test_default_archive_matches_expected_grid_and_detects_missing_run(
    tmp_path,
):
    archive = ROOT / "benchmarks" / "models" / "partial.json"
    rows = json.loads(archive.read_text(encoding="utf-8"))

    # The committed archive is complete before testing the missing-trial case.
    report = bench_report.model_picks(ROOT / "benchmarks")
    assert sum(model["runs"] for model in report["models"]) == 90

    missing_trial = {
        "provider": "openai:gpt-6-luna",
        "task": "t11",
        "run": 2,
    }
    reduced_rows = [
        row
        for row in rows
        if not all(row.get(key) == value for key, value in missing_trial.items())
    ]
    assert len(reduced_rows) == len(rows) - 1
    assert not any(
        all(row.get(key) == value for key, value in missing_trial.items())
        for row in reduced_rows
    )

    reduced_archive = tmp_path / "models" / "partial.json"
    reduced_archive.parent.mkdir(parents=True)
    reduced_archive.write_text(json.dumps(reduced_rows), encoding="utf-8")

    with pytest.raises(
        ValueError,
        match=r"Incomplete or duplicate fixture runs for openai:gpt-6-luna",
    ):
        bench_report.model_picks(tmp_path)


def test_custom_feasibility_input_does_not_require_the_default_trial_grid(tmp_path):
    custom_rows = [
        {"provider": "custom:model", "task": "my-task", "run": 1, "ok": False},
    ]
    custom_input = tmp_path / "custom.json"
    custom_input.write_text(json.dumps(custom_rows), encoding="utf-8")

    loaded = prediction.load_rows(custom_input)
    report = prediction.analyze(loaded)

    assert report["dataset"]["runs"] == 1
    assert report["dataset"]["distinct_task_fixtures"] == 1
    assert report["dataset"]["failures"] == 1
