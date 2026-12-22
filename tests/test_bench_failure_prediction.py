"""Tests for the offline task-failure prediction feasibility report."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "bench_failure_prediction.py"
SPEC = importlib.util.spec_from_file_location("bench_failure_prediction", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
prediction = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = prediction
SPEC.loader.exec_module(prediction)


def sample_rows():
    return [
        {"provider": "openai:model-a", "task": "t01", "run": 1, "ok": True, "task_ms": 120, "cost": 0.01},
        {"provider": "openai:model-a", "task": "t01", "run": 2, "ok": False, "task_ms": 180, "cost": 0.02},
        {"provider": "openai:model-a", "task": "t02", "run": 1, "ok": True, "task_ms": 100, "cost": 0.01},
        {"provider": "other:model-b", "task": "t01", "run": 1, "ok": True, "task_ms": 90, "cost": 0.01},
    ]


def test_wilson_interval_contains_observed_rate():
    low, high = prediction.wilson_interval(7, 10)
    assert low < 0.7 < high


def test_wilson_interval_rejects_invalid_counts():
    with pytest.raises(ValueError):
        prediction.wilson_interval(2, 0)
    with pytest.raises(ValueError):
        prediction.wilson_interval(4, 3)


def test_analysis_counts_runs_and_distinct_task_groups():
    report = prediction.analyze(sample_rows())
    assert report["dataset"]["runs"] == 4
    assert report["dataset"]["distinct_task_fixtures"] == 2
    assert report["dataset"]["successes"] == 3
    assert report["dataset"]["failures"] == 1
    assert report["validation"]["independent_task_groups"] == 2


def test_post_outcome_columns_are_excluded_from_features():
    report = prediction.analyze(sample_rows())
    audit = report["feature_audit"]
    assert audit["candidate_pre_execution_fields"] == ["provider"]
    assert audit["post_outcome_fields_excluded"] == ["cost", "task_ms"]
    assert audit["task_identifier_not_generalizable"] is True


def test_small_fixture_set_does_not_claim_a_trained_predictor():
    report = prediction.analyze(sample_rows())
    assert report["training_assessment"]["status"] == "not_recommended"
    assert report["validation"]["model_metrics_computed"] is False


def test_duplicate_provider_task_run_is_rejected(tmp_path):
    rows = sample_rows()
    rows.append(dict(rows[0]))
    path = tmp_path / "duplicate.json"
    import json

    path.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        prediction.load_rows(path)


def test_invalid_target_type_is_rejected(tmp_path):
    import json

    path = tmp_path / "invalid.json"
    path.write_text(json.dumps([{"provider": "p", "task": "t", "run": 1, "ok": 1}]), encoding="utf-8")
    with pytest.raises(ValueError, match="ok must be a boolean"):
        prediction.load_rows(path)


def test_empty_dataset_is_rejected():
    with pytest.raises(ValueError, match="at least one"):
        prediction.analyze([])


def test_text_report_discloses_no_classifier_was_trained():
    report = prediction.analyze(sample_rows())
    rendered = prediction.format_text(report)
    assert "NOT RECOMMENDED" in rendered
    assert "No classifier was trained" in rendered
