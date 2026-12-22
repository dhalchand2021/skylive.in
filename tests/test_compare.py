"""Compare saved evaluation reports/traces and flag regressions."""

from __future__ import annotations

import copy
import json
import socket

import pytest

from freefall import cli
from freefall.evaluation import COMPARE_METRICS, build_report, compare_files, compare_traces

from freefall.evaluation.fixtures import run_scripted


def _write(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _trace_file(path, traces):
    return _write(path, {"version": 1, "mode": "scripted", "runs": traces})


def _report_file(path, traces):
    return _write(path, build_report(traces))


def _task(traces, name):
    return next(t for t in traces if t["task"] == name)


def _fail_requirement(traces, task_name):
    out = copy.deepcopy(traces)
    t = _task(out, task_name)
    for obs in reversed(t["observations"]):
        for el in obs.get("elements", []):
            if el.get("id") in ("result-label", "status-label"):
                el["value"] = "Unexpected"
                return out, t
    raise AssertionError(f"no result element in {task_name}")


def _metric_keys_present(block):
    assert set(block["changes"]) == set(COMPARE_METRICS)
    assert set(block["metrics"]) == set(COMPARE_METRICS)
    assert set(block["baseline"]) == set(COMPARE_METRICS)
    assert set(block["candidate"]) == set(COMPARE_METRICS)
    for metric in COMPARE_METRICS:
        detail = block["metrics"][metric]
        assert set(detail) == {"baseline", "candidate", "delta", "regressed", "improved"}


def test_compare_identical_reports_and_traces_shows_no_changes(tmp_path, capsys):
    traces = run_scripted(seed=1)
    base_trace = _trace_file(tmp_path / "base-trace.json", traces)
    cand_report = _report_file(tmp_path / "cand-report.json", traces)
    assert cli.main(["eval", "compare", str(base_trace), str(cand_report), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["schema"] == "freefall.eval.v1" and report["kind"] == "compare"
    assert report["threshold"] == 0.0 and report["threshold_crossed"] is False
    assert report["threshold_reasons"] == []
    assert report["regressed"] == [] and report["newly_failing"] == [] and report["newly_recovered"] == []
    _metric_keys_present(report["overall"])
    assert all(delta == 0 for delta in report["overall"]["changes"].values())
    assert len(report["fixtures"]) == 4 and len(report["tasks"]) == 7
    for row in report["fixtures"] + report["tasks"]:
        _metric_keys_present(row)
        assert row["regressed"] is False
        assert all(delta == 0 for delta in row["changes"].values())
    assert cli.main(["eval", "compare", str(base_trace), str(cand_report)]) == 0
    human = capsys.readouterr().out
    assert "Evaluation comparison" in human and "Per-fixture changes:" in human and "Per-task changes:" in human
    assert "Regressed tasks: none" in human and "Newly failing tasks: none" in human
    assert "Newly recovered tasks: none" in human and "Traceback" not in human


def test_compare_flags_newly_failing_task_and_threshold(tmp_path, capsys):
    baseline = run_scripted(seed=1)
    candidate, _ = _fail_requirement(baseline, "browser.dom_search")
    base_path = _report_file(tmp_path / "base.json", baseline)
    cand_path = _trace_file(tmp_path / "cand.json", candidate)
    assert cli.main(["eval", "compare", str(base_path), str(cand_path), "--threshold", "0.01", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["threshold_crossed"] is True and report["threshold_reasons"]
    assert report["newly_failing"] == ["browser.dom_search"]
    assert "browser.dom_search" in report["regressed"]
    assert report["newly_recovered"] == []
    task = next(r for r in report["tasks"] if r["task"] == "browser.dom_search")
    assert task["newly_failing"] is True and task["newly_recovered"] is False
    assert task["metrics"]["task_success"]["baseline"] == 1.0
    assert task["metrics"]["task_success"]["candidate"] == 0.0
    assert task["changes"]["task_success"] == -1.0
    fixture = next(r for r in report["fixtures"] if r["fixture"] == "browser")
    assert fixture["changes"]["task_success"] < 0 and fixture["regressed"] is True
    assert report["overall"]["changes"]["task_success"] < 0
    assert report["overall"]["regressed"] is True and report["overall"]["threshold_crossed"] is True
    assert any("task browser.dom_search task_success" in reason for reason in report["threshold_reasons"])
    # A threshold larger than the regression passes, while a failing task is still listed.
    assert cli.main(["eval", "compare", str(base_path), str(cand_path), "--threshold", "2", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["threshold_crossed"] is False and report["newly_failing"] == ["browser.dom_search"]
    assert cli.main(["eval", "compare", str(base_path), str(cand_path)]) == 1
    human = capsys.readouterr().out
    assert "Newly failing tasks: browser.dom_search" in human
    assert "Threshold crossed (0):" in human
    assert "browser.dom_search" in human and "REGRESSED" in human


def test_compare_flags_newly_recovered_task(tmp_path, capsys):
    good = run_scripted(seed=1)
    baseline, _ = _fail_requirement(good, "electron.send_recovery")
    base_path = _trace_file(tmp_path / "base.json", baseline)
    cand_path = _report_file(tmp_path / "cand.json", good)
    assert cli.main(["eval", "compare", str(base_path), str(cand_path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["newly_recovered"] == ["electron.send_recovery"]
    assert report["newly_failing"] == [] and report["regressed"] == []
    task = next(r for r in report["tasks"] if r["task"] == "electron.send_recovery")
    assert task["newly_recovered"] is True and task["newly_failing"] is False
    assert task["changes"]["task_success"] == 1.0
    assert report["overall"]["changes"]["task_success"] > 0
    assert report["overall"]["threshold_crossed"] is False
    assert cli.main(["eval", "compare", str(base_path), str(cand_path)]) == 0
    human = capsys.readouterr().out
    assert "Newly recovered tasks: electron.send_recovery" in human


def test_compare_reports_all_metric_changes_for_fixtures_and_tasks(tmp_path, capsys):
    baseline = run_scripted("browser", seed=1)
    candidate = copy.deepcopy(baseline)
    task = _task(candidate, "browser.dom_search")
    first = task["actions"][0]
    first["expected"] = {"id": "other", "rect": [0, 0, 1, 1]}
    first["grounded"] = False
    first["false_action"] = True
    first["cost_usd"] = float(first["cost_usd"]) + 0.01
    second = task["actions"][1]
    second["click"] = {"x": 0, "y": 0}
    task["approvals"].append(
        {
            "id": "ap-extra",
            "seq": 999,
            "action": first["id"],
            "required": True,
            "approved": True,
            "status": "approved",
            "human": True,
            "action_key": "k",
            "observation": first["observation"],
        }
    )
    task["actions"].append(copy.deepcopy(first))
    task["actions"][-1]["id"] = "a-extra"
    task["actions"][-1]["line"] = "note"
    task["actions"][-1]["expected"] = None
    task["actions"][-1]["click"] = None
    task["actions"][-1]["false_action"] = False
    task["actions"][-1]["cost_usd"] = 0.02
    task["outcomes"].append({"id": "out-extra", "seq": 1000, "action": "a-extra", "status": "ok"})
    base_path = _report_file(tmp_path / "base.json", baseline)
    cand_path = _report_file(tmp_path / "cand.json", candidate)
    assert cli.main(["eval", "compare", str(base_path), str(cand_path), "--threshold", "0.01", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    row = next(r for r in report["tasks"] if r["task"] == "browser.dom_search")
    _metric_keys_present(row)
    assert row["changes"]["grounding_accuracy"] == -0.5
    assert row["changes"]["click_accuracy"] == -1.0
    assert row["changes"]["false_action_rate"] == 0.333333
    assert row["changes"]["human_interventions"] == 1
    assert row["changes"]["human_interventions_per_task"] == 1
    assert row["changes"]["steps"] == 1 and row["changes"]["steps_per_task"] == 1
    assert row["changes"]["cost_usd"] == 0.03 and row["changes"]["cost_per_task"] == 0.03
    assert row["changes"]["recovery_rate"] == 0
    for metric in ("grounding_accuracy", "click_accuracy", "false_action_rate", "human_interventions", "steps"):
        assert row["metrics"][metric]["regressed"] is True
        assert row["metrics"][metric]["candidate"] == row["candidate"][metric]
        assert row["metrics"][metric]["baseline"] == row["baseline"][metric]
        assert row["metrics"][metric]["delta"] == row["changes"][metric]
    fixture = next(r for r in report["fixtures"] if r["fixture"] == "browser")
    _metric_keys_present(fixture)
    assert fixture["changes"]["grounding_accuracy"] < 0 and fixture["changes"]["false_action_rate"] > 0
    assert fixture["regressed"] is True and fixture["threshold_crossed"] is True
    assert report["overall"]["regressed"] is True and report["overall"]["threshold_crossed"] is True
    assert "browser.dom_search" in report["regressed"]
    assert report["newly_failing"] == []  # the task is still successful, only its metrics regressed
    # A large chosen threshold passes even though the regressions are listed.
    assert cli.main(["eval", "compare", str(base_path), str(cand_path), "--threshold", "2", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["threshold_crossed"] is False and "browser.dom_search" in report["regressed"]


def test_compare_only_reads_files_and_writes_its_report(tmp_path, monkeypatch, capsys):
    traces = run_scripted(seed=1)
    base = _report_file(tmp_path / "base.json", traces)
    cand = _trace_file(tmp_path / "cand.json", traces)
    original = (base.read_text(encoding="utf-8"), cand.read_text(encoding="utf-8"))
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used")))
    out = tmp_path / "compare.json"
    assert cli.main(["eval", "compare", str(base), str(cand), "--json", "--out", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert json.loads(out.read_text(encoding="utf-8")) == report
    assert (base.read_text(encoding="utf-8"), cand.read_text(encoding="utf-8")) == original
    assert compare_files(base, cand)["overall"]["changes"] == report["overall"]["changes"]
    assert compare_traces(traces, traces)["regressed"] == []


def test_compare_errors_are_clean(tmp_path, capsys):
    good = _report_file(tmp_path / "good.json", run_scripted("ocr", seed=1))
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    empty = _write(tmp_path / "empty.json", {"version": 1, "runs": []})
    assert cli.main(["eval", "compare", str(tmp_path / "missing.json"), str(good)]) == 1
    err = capsys.readouterr().err
    assert "cannot compare" in err and "Traceback" not in err
    assert cli.main(["eval", "compare", str(good), str(bad)]) == 1
    assert "cannot compare" in capsys.readouterr().err
    assert cli.main(["eval", "compare", str(good), str(empty)]) == 1
    assert "cannot compare" in capsys.readouterr().err
    assert cli.main(["eval", "compare", str(good), str(good), "--threshold", "-1"]) == 2
    assert "positive" in capsys.readouterr().err


def test_compare_functions_work_on_traces_directly():
    traces = run_scripted("electron", seed=1)
    base = copy.deepcopy(traces)
    for obs in base[0]["observations"]:
        for el in obs.get("elements", []):
            if el.get("id") == "status-label":
                el["value"] = "Unexpected"
    report = compare_traces(base, traces)
    assert report["newly_failing"] == [] and report["newly_recovered"] == ["electron.send_recovery"]
    assert report["tasks"][0]["changes"]["task_success"] == 1.0
    with pytest.raises(ValueError):
        compare_traces([], traces)
