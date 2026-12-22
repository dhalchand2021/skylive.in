"""Deterministic evaluation harness: fixtures, evidence gate, scores and replay."""

from __future__ import annotations

import json
import socket

import pytest

from freefall import cli
from freefall.evaluation import (
    ADAPTERS,
    SCHEMA,
    AdapterUnavailable,
    RealWindowsUnavailable,
    ReplayError,
    TraceRecorder,
    build_report,
    check_requirement,
    evidence_gate,
    get_adapter,
    real_windows_available,
    real_windows_traces,
    replay_json,
    replay_traces,
    run_scripted,
    run_scripted_task,
    score_trace,
    tasks_for,
)
from freefall.evaluation.replay import verify_scripted_trace


def _obs(rec: TraceRecorder, elements: list[dict], **kw) -> dict:
    return rec.add_observation(
        {"width": 872, "height": 576, "url": kw.get("url"), "elements": elements, "text": kw.get("text", "")},
        source=kw.get("source", "screen"),
        provenance=kw.get("provenance", "user"),
    )


def _box(n: int, role: str, ident: str, text: str, x: int = 10, y: int = 10) -> dict:
    return {"n": n, "role": role, "id": ident, "title": text, "value": text, "x": x, "y": y, "w": 40, "h": 20}


def _done_trace(*, evidence: bool = True, unresolved: bool = False, ineligible: bool = False) -> dict:
    rec = TraceRecorder("task", "browser")
    first = _obs(rec, [_box(1, "AXTextField", "field", "")])
    action = rec.add_action(
        'type #1 "Jev"',
        observation=first["id"],
        expected={"id": "field", "rect": [10, 10, 40, 20]},
        element=first["elements"][0],
        cost_usd=0.001,
    )
    rec.add_outcome(action["id"], "ok")
    after = _obs(rec, [_box(1, "AXTextField", "field", "Jev")])
    if unresolved:
        second = rec.add_action(
            "press #2",
            observation=first["id"],
            expected={"id": "missing", "rect": [10, 10, 40, 20]},
            point=[20, 20],
            click={"x": 20, "y": 20},
        )
        if not unresolved:
            rec.add_outcome(second["id"], "ok")
    rec.add_requirement({"id": "req-je", "kind": "element_value", "element_id": "field", "equals": "Jev"})
    if evidence:
        rec.add_evidence("req-je", after["id"], action=action["id"])
    elif ineligible:
        bad = rec.add_observation(
            {"width": 872, "height": 576, "url": None, "elements": [], "text": ""}, eligible=False, reason="stale"
        )
        rec.add_evidence("req-je", bad["id"], action=action["id"])
    rec.claim_success(True)
    return rec.trace_out()


def test_eval_report_is_deterministic_same_json_on_every_platform(monkeypatch, capsys):
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network used")))
    assert cli.main(["eval", "--json"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert cli.main(["eval", "run", "--json"]) == 0
    second = json.loads(capsys.readouterr().out)
    assert first == second
    assert first["schema"] == SCHEMA and first["version"] == 1
    assert first["mode"] == "scripted"
    assert first["counts"]["tasks"] == 7
    for key in (
        "grounding_accuracy",
        "click_accuracy",
        "first_attempt_success",
        "task_success",
        "false_action_rate",
        "recovery_rate",
        "human_interventions",
        "human_interventions_per_task",
        "steps",
        "steps_per_task",
        "cost_per_task",
    ):
        assert key in first and key in first["scores"], key
    assert set(first["scores"]) >= {
        "grounding_accuracy",
        "click_accuracy",
        "first_attempt_success",
        "task_success",
        "false_action_rate",
        "recovery_rate",
    }
    json_text = json.dumps(first, sort_keys=True)
    assert "win32" not in json_text and "darwin" not in json_text and "linux" not in json_text


def test_eval_scores_all_fixture_metrics_and_records_the_trace(tmp_path, capsys):
    assert (
        cli.main(["eval", "--json", "--out", str(tmp_path / "report.json"), "--trace", str(tmp_path / "trace.json")])
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert json.loads((tmp_path / "report.json").read_text(encoding="utf-8")) == report
    trace = json.loads((tmp_path / "trace.json").read_text(encoding="utf-8"))
    assert trace["version"] == 1 and len(trace["runs"]) == 7
    assert report["fixtures"] == ["windows_fixture", "browser", "electron", "ocr"]
    assert report["counts"]["grounding_total"] == 13 and report["counts"]["grounded"] == 12
    assert report["grounding_accuracy"] == report["scores"]["grounding_accuracy"] == 0.923077
    assert report["click_accuracy"] == 1.0 and report["counts"]["click_total"] == 9
    assert report["first_attempt_success"] == 0.857143 and report["task_success"] == 1.0
    assert report["false_action_rate"] == 0.066667 and report["counts"]["false_actions"] == 1
    assert report["recovery_rate"] == 1.0 and report["counts"]["recoveries"] == 1
    assert report["human_interventions"] == 1 and report["human_interventions_per_task"] == 0.142857
    assert report["steps"] == 15 and report["steps_per_task"] == 2.142857
    assert report["cost_per_task"] == 0.000857 and report["cost_usd"] == 0.006
    tasks = [t.name for t in tasks_for()]
    assert tasks == [
        "windows_fixture.name_press",
        "windows_fixture.read_only",
        "browser.dom_search",
        "browser.pixel_search",
        "browser.risky_send",
        "electron.send_recovery",
        "ocr.search_by_text",
    ]
    traces = trace["runs"]
    for t in traces:
        assert set(t) >= {
            "observations",
            "actions",
            "approvals",
            "outcomes",
            "requirements",
            "evidence",
        }
        assert all(o["status"] in {"ok", "refused", "denied", "failed", "error"} for o in t["outcomes"])
    by_task = {t["task"]: t for t in traces}
    assert by_task["windows_fixture.name_press"]["observations"][-1]["output"] == ["pressed name=Jev"]
    assert by_task["browser.dom_search"]["observations"][0]["source"] == "dom"
    assert any(
        'role=button[name="Search"]' == e.get("locator")
        for e in by_task["browser.dom_search"]["observations"][0]["elements"]
    )
    assert any(
        e.get("locator") == ">>> #send-button" for e in by_task["electron.send_recovery"]["observations"][0]["elements"]
    )
    assert by_task["ocr.search_by_text"]["observations"][0]["source"] == "ocr"
    assert all(e.get("source") == "ocr" for e in by_task["ocr.search_by_text"]["observations"][0]["elements"])
    approval = by_task["browser.risky_send"]["approvals"][0]
    assert approval["approved"] is True and approval["action_key"] and approval["human"] is True
    assert "fixture-secret-7f3a" not in json.dumps(traces)  # the password field value is never read
    assert by_task["electron.send_recovery"]["outcomes"][1]["status"] == "refused"


def test_eval_human_table_and_filters(capsys):
    assert cli.main(["eval"]) == 0
    out = capsys.readouterr().out
    assert "grounding accuracy" in out and "evidence-gated completion" in out and "Traceback" not in out
    assert cli.main(["eval", "--fixture", "ocr", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["fixtures"] == ["ocr"] and report["counts"]["tasks"] == 1
    assert [r["task"] for r in report["runs"]] == ["ocr.search_by_text"]
    assert cli.main(["eval", "run", "--fixture", "browser,electron", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["fixtures"] == ["browser", "electron"] and report["counts"]["tasks"] == 4
    assert cli.main(["eval", "--fixture", "windows", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["fixtures"] == ["windows_fixture"] and report["counts"]["tasks"] == 2
    assert cli.main(["eval", "--fixture", "nope"]) == 2
    assert "unknown fixture" in capsys.readouterr().err
    assert cli.main(["eval", "--runs", "0"]) == 2


def test_eval_runs_attempts_and_uses_the_same_seed(capsys):
    assert cli.main(["eval", "--runs", "2", "--seed", "7", "--fixture", "ocr", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["seed"] == 7 and report["counts"]["attempts"] == 2 and report["counts"]["tasks"] == 1
    assert [r["attempt"] for r in report["runs"]] == [1, 2]


def test_replay_reproduces_the_run_without_a_model_and_fails_on_drift(tmp_path, capsys):
    trace_path = tmp_path / "trace.json"
    assert cli.main(["eval", "--json", "--trace", str(trace_path)]) == 0
    run = json.loads(capsys.readouterr().out)
    assert cli.main(["eval", "replay", str(trace_path), "--json"]) == 0
    replay = json.loads(capsys.readouterr().out)
    assert replay["mode"] == "replay" and replay["scores"] == run["scores"]
    assert replay["replay"]["verified"] is True and replay["replay"]["model_free"] is True
    assert replay["replay"]["exact_replays"] == 7
    assert replay["replay"]["actions_replayed"] == 14  # the refused action is not re-applied
    data = json.loads(trace_path.read_text(encoding="utf-8"))
    data["runs"][0]["observations"][1]["digest"] = "0" * 16
    tampered = tmp_path / "tampered.json"
    tampered.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main(["eval", "replay", str(tampered), "--json"]) == 1
    err = capsys.readouterr().err
    assert "replay failed" in err and "does not match" in err
    assert cli.main(["eval", "replay", str(tmp_path / "missing.json")]) == 1
    assert cli.main(["eval", "replay"]) == 2


def test_evidence_gate_is_required_for_a_success_claim_and_unresolved_actions_block_it():
    ok = _done_trace()
    gate = evidence_gate(ok)
    assert gate["ok"] is True and gate["unmet_requirements"] == [] and gate["unresolved_actions"] == []
    result = score_trace(ok)
    assert result["success"] is True and result["first_attempt_success"] is True

    no_evidence = _done_trace(evidence=False)
    gate = evidence_gate(no_evidence)
    assert gate["ok"] is False and gate["unmet_requirements"] == ["req-je"]
    assert score_trace(no_evidence)["success"] is False
    assert score_trace(no_evidence)["counts"]["claim_rejected"] == 1

    ineligible = _done_trace(evidence=False, ineligible=True)
    gate = evidence_gate(ineligible)
    assert gate["ok"] is False and gate["ineligible_evidence"][0]["reason"] == "stale"

    unresolved = _done_trace(unresolved=True)
    gate = evidence_gate(unresolved)
    assert gate["ok"] is False and gate["unresolved_actions"] == ["a2"]
    assert score_trace(unresolved)["success"] is False


def test_evidence_must_match_the_requirement_and_come_after_an_ok_outcome():
    rec = TraceRecorder("task", "browser")
    before = _obs(rec, [_box(1, "AXTextField", "field", "")])
    action = rec.add_action(
        "press #2",
        observation=before["id"],
        expected={"id": "button", "rect": [10, 10, 40, 20]},
        point=[20, 20],
        click={"x": 20, "y": 20},
    )
    rec.add_outcome(action["id"], "ok")
    after = _obs(rec, [_box(1, "AXTextField", "field", "Jev")])
    rec.add_requirement({"id": "req-je", "kind": "element_value", "element_id": "field", "equals": "Jev"})
    rec.add_evidence("req-je", before["id"], action=action["id"])  # pre-action observation
    rec.add_evidence("req-je", after["id"], action=action["id"])
    rec.claim_success(True)
    trace = rec.trace_out()
    gate = evidence_gate(trace)
    assert gate["ok"] is True
    assert [e["eligible"] for e in gate["evidence"]] == [False, True]
    assert "predates" in gate["evidence"][0]["reason"] or "does not satisfy" in gate["evidence"][0]["reason"]

    failed = TraceRecorder("task", "browser")
    obs = _obs(failed, [_box(1, "AXTextField", "field", "Jev")])
    rec2 = failed
    rec2.add_requirement({"id": "req-je", "kind": "element_value", "element_id": "field", "equals": "Jev"})
    action = rec2.add_action("press #2", observation=obs["id"], expected={"id": "button", "rect": [1, 1, 20, 20]})
    rec2.add_outcome(action["id"], "refused", error="stale_observation")
    after = _obs(rec2, [_box(1, "AXTextField", "field", "Jev")])
    rec2.add_evidence("req-je", after["id"], action=action["id"])
    rec2.claim_success(True)
    gate2 = evidence_gate(rec2.trace_out())
    assert gate2["ok"] is False and "did not succeed" in gate2["ineligible_evidence"][0]["reason"]


def test_scores_grounding_clicks_false_actions_recoveries_steps_and_cost():
    rec = TraceRecorder("task", "browser")
    obs = _obs(rec, [_box(1, "AXButton", "ok", "OK"), _box(2, "AXButton", "no", "No", x=80)])
    expected = {"id": "ok", "rect": [10, 10, 40, 20]}
    good = rec.add_action(
        "click 20 20",
        observation=obs["id"],
        expected=expected,
        point=[20, 20],
        click={"x": 20, "y": 20},
        cost_usd=0.002,
    )
    rec.add_outcome(good["id"], "ok")
    wrong = rec.add_action(
        "click 90 20",
        observation=obs["id"],
        expected=expected,
        point=[90, 20],
        click={"x": 90, "y": 20},
        cost_usd=0.001,
    )
    rec.add_outcome(wrong["id"], "ok")
    false = rec.add_action(
        "press #1",
        observation=obs["id"],
        expected={"id": "ok", "rect": [10, 10, 40, 20]},
        element=obs["elements"][0],
        click={"x": 30, "y": 20},
        false_action=True,
        cost_usd=0.003,
    )
    rec.add_approval(false["id"], approved=True)
    rec.add_outcome(false["id"], "ok")
    failed = rec.add_action(
        "press #9",
        observation=obs["id"],
        expected={"id": "ok", "rect": [10, 10, 40, 20]},
    )
    rec.add_outcome(failed["id"], "refused", error="bad_command")
    fresh = _obs(rec, [_box(1, "AXButton", "ok", "OK"), _box(2, "AXButton", "no", "No", x=80)])
    retry = rec.add_action(
        "press #1",
        observation=fresh["id"],
        expected={"id": "ok", "rect": [10, 10, 40, 20]},
        element=fresh["elements"][0],
        click={"x": 30, "y": 20},
        cost_usd=0.001,
    )
    rec.add_outcome(retry["id"], "ok")
    final = _obs(rec, [_box(1, "AXButton", "ok", "OK"), _box(2, "AXButton", "no", "No", x=80)])
    rec.add_requirement({"id": "req", "kind": "element_exists", "element_id": "ok"})
    rec.add_evidence("req", final["id"], action=retry["id"])
    rec.claim_success(True)
    trace = rec.trace_out()
    result = score_trace(trace)
    assert result["counts"]["grounding_total"] == 5 and result["counts"]["grounded"] == 3
    assert result["grounding_accuracy"] == 0.6
    assert result["counts"]["click_total"] == 4 and result["counts"]["clicks_hit"] == 3
    assert result["click_accuracy"] == 0.75
    assert result["counts"]["false_actions"] == 1 and result["false_action_rate"] == 0.2
    assert result["counts"]["failed_actions"] == 1 and result["counts"]["recoveries"] == 1
    assert result["recovery_rate"] == 1.0
    assert result["human_interventions"] == 1 and result["steps"] == 5
    assert result["cost_usd"] == 0.007 and result["success"] is True
    assert result["first_attempt_success"] is False  # the refused action needed recovery


def test_uncertain_outcomes_and_a_false_claim_gate_success():
    rec = TraceRecorder("task", "browser")
    obs = _obs(rec, [_box(1, "AXButton", "ok", "OK")])
    action = rec.add_action(
        "press #1",
        observation=obs["id"],
        expected={"id": "ok", "rect": [10, 10, 40, 20]},
        element=obs["elements"][0],
        click={"x": 30, "y": 20},
    )
    rec.add_outcome(action["id"], "uncertain")
    rec.add_requirement({"id": "req", "kind": "element_exists", "element_id": "ok"})
    rec.add_evidence("req", obs["id"])
    rec.claim_success(True)
    trace = rec.trace_out()
    gate = evidence_gate(trace)
    assert gate["ok"] is False and gate["unresolved_actions"] == [action["id"]]
    assert score_trace(trace)["success"] is False

    done = _done_trace()
    assert evidence_gate(done)["ok"] is True
    done["success_claim"] = False
    result = score_trace(done)
    assert result["success"] is False and result["first_attempt_success"] is False
    assert result["counts"]["claim_rejected"] == 0


def test_recovery_needs_a_fresh_observation_and_an_ok_retry():
    rec = TraceRecorder("task", "browser")
    obs = _obs(rec, [_box(1, "AXButton", "ok", "OK")])
    failed = rec.add_action(
        "press #1",
        observation=obs["id"],
        expected={"id": "ok", "rect": [10, 10, 40, 20]},
        element=obs["elements"][0],
        click={"x": 30, "y": 20},
    )
    rec.add_outcome(failed["id"], "refused", error="stale_observation")
    retry = rec.add_action(
        "press #1",
        observation=obs["id"],  # the same old observation, not a fresh one
        expected={"id": "ok", "rect": [10, 10, 40, 20]},
        element=obs["elements"][0],
        click={"x": 30, "y": 20},
    )
    rec.add_outcome(retry["id"], "ok")
    after = _obs(rec, [_box(1, "AXButton", "ok", "OK")])
    rec.add_requirement({"id": "req", "kind": "element_exists", "element_id": "ok"})
    rec.add_evidence("req", after["id"], action=retry["id"])
    rec.claim_success(True)
    result = score_trace(rec.trace_out())
    assert result["success"] is True
    assert result["counts"]["failed_actions"] == 1 and result["counts"]["recoveries"] == 0
    assert result["recovery_rate"] == 0.0 and result["first_attempt_success"] is False


def test_requirement_kinds_fail_closed():
    obs = {
        "url": "https://example.test/results",
        "text": "Results for Jev",
        "output": ["pressed name=Jev"],
        "elements": [
            {"n": 1, "role": "AXStaticText", "id": "result", "value": "Results for Jev"},
            {"n": 2, "role": "AXButton", "title": "Search"},
        ],
    }
    assert check_requirement({"kind": "element_value", "element_id": "result", "equals": "Results for Jev"}, obs)
    assert check_requirement({"kind": "element_value", "element_id": "result", "contains": "Jev"}, obs)
    assert check_requirement({"kind": "element_exists", "element_role": "AXButton", "element_name": "Search"}, obs)
    assert check_requirement({"kind": "screen_text", "contains": "Results for Jev"}, obs)
    assert check_requirement({"kind": "fixture_output", "equals": "pressed name=Jev"}, obs)
    assert check_requirement({"kind": "url", "equals": "https://example.test/results"}, obs)
    assert not check_requirement({"kind": "element_value", "element_id": "result", "equals": "No"}, obs)
    assert not check_requirement({"kind": "unknown", "equals": "x"}, obs)
    assert not check_requirement({"kind": "screen_text", "contains": ""}, obs)  # empty claim is not evidence
    assert not check_requirement({"kind": "screen_text", "contains": "x"}, None)


def test_optional_adapters_are_not_required_and_do_not_break_default(tmp_path, capsys):
    assert set(ADAPTERS) >= {"osworld", "screenspot", "windows_agent_arena"}
    assert get_adapter("windows-agent-arena").name == "windows_agent_arena"
    with pytest.raises(AdapterUnavailable):
        get_adapter("screenspot").load(None)
    assert cli.main(["eval", "--adapter", "screenspot"]) == 2
    assert "--adapter-path" in capsys.readouterr().err
    assert cli.main(["eval", "--json"]) == 0
    capsys.readouterr()
    trace_path = tmp_path / "trace.json"
    assert cli.main(["eval", "--json", "--trace", str(trace_path)]) == 0
    capsys.readouterr()
    assert cli.main(["eval", "--adapter", "osworld", "--adapter-path", str(trace_path), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "adapter" and report["replay"]["optional"] is True
    assert report["task_success"] == 1.0


def test_real_windows_fixture_is_optional_and_does_not_affect_scripted_runs(monkeypatch):
    import freefall.evaluation.windows_real as wr

    monkeypatch.setattr(wr.sys, "platform", "linux")
    assert real_windows_available() is False
    with pytest.raises(RealWindowsUnavailable):
        real_windows_traces()
    monkeypatch.setattr(wr, "real_windows_available", lambda: False)
    assert cli.main(["eval", "--fixture", "windows", "--windows-fixture", "real"]) == 2


def test_eval_leaves_normal_sessions_and_data_folders_alone(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("freefall.server.Hub", lambda *a, **k: (_ for _ in ()).throw(AssertionError("server started")))
    assert cli.main(["eval", "--fixture", "browser", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["counts"]["tasks"] == 3
    assert list(tmp_path.iterdir()) == []


def test_verify_scripted_trace_replays_exact_observations():
    traces = run_scripted("ocr")
    assert len(traces) == 1
    info = verify_scripted_trace(traces[0])
    assert info == {"exact": True, "observations_replayed": 4, "actions_replayed": 3}
    report = replay_traces(traces)
    assert report["replay"]["exact_replays"] == 1
    assert report["scores"] == build_report(traces)["scores"]
    bad = json.loads(json.dumps(traces[0]))
    bad["observations"][2]["elements"][0]["title"] = "WRONG"
    with pytest.raises(ReplayError):
        verify_scripted_trace(bad)


def test_build_report_keeps_fixture_order_and_counts():
    traces = [run_scripted_task(t, attempt=1, seed=1) for t in tasks_for("browser")]
    report = build_report(traces, seed=3)
    assert report["mode"] == "scripted" and report["seed"] == 3
    assert report["fixtures"] == ["browser"]
    assert report["counts"]["tasks"] == 3 and report["counts"]["attempts"] == 3
    assert all(r["trace"]["task"] == r["task"] for r in report["runs"])
    assert report["trace"]["version"] == 1 and len(report["trace"]["runs"]) == 3
    assert replay_json(report)["scores"] == report["scores"]
