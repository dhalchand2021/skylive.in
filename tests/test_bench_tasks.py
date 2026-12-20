import json
from copy import deepcopy

import pytest

from scripts import bench_tasks as bench


@pytest.mark.parametrize("task", list(bench.GOALS))
@pytest.mark.parametrize("locale", ["en", "zh"])
def test_every_instruction_has_positive_delayed_and_false_success_controls(task, locale):
    good, late, lost = (bench.score(bench.demo(task, locale, k)) for k in ("normal", "delayed", "lost"))
    assert good["status"] == late["status"] == "passed"
    assert late["first_verified_ms"] == good["first_verified_ms"] + 250
    assert lost["acknowledged"] and lost["false_completion"] and lost["status"] == "wrong_state"
    assert not lost["first_verified_ms"]


def test_semantic_paths_and_claims_are_independent():
    trace = bench.demo("search", "en", "normal")
    trace["steps"] = trace["steps"][-1:]
    trace["steps"][0]["action"] = "submit-with-return"
    trace["claimed"] = False
    row = bench.score(trace)
    assert row["status"] == "passed" and not row["claimed"]
    assert bench.evaluate([trace])["false_completion_rate"] is None


@pytest.mark.parametrize(
    "task,field,bad",
    [
        ("open-second", "opened", "Opened Jev result 1"),
        ("replace", "query", "NewNew"),
        ("select", "selected", "2"),
        ("scroll", "scrolled", True),
    ],
)
def test_reject_wrong_record_repeated_input_or_wrong_type(task, field, bad):
    trace = bench.demo(task, "en", "normal")
    trace["steps"][-1]["observed"][field] = bad
    assert bench.score(trace)["false_completion"]


def test_attempts_are_reset():
    a = bench.demo("search", "zh", "normal")
    a["steps"][0]["observed"]["other_field"] = "overwritten"
    assert bench.score(a)["first_protected_change"] == 1
    assert bench.score(a)["status"] == "side_effect"
    assert bench.score(bench.demo("search", "zh", "normal"))["status"] == "passed"


@pytest.mark.parametrize("locale", ["en", "zh"])
def test_read_the_label_after_a_search(locale):
    label = bench.demo("search", locale, "normal")["steps"][-1]["observed"]
    trace = bench.demo("answer", locale, "delayed")
    trace["initial"] = label
    trace["steps"][0]["observed"] = label
    final = trace["steps"][-1]
    final["observed"] = dict(label, answer="Results for Jev")
    result = bench.score(trace)
    assert result["status"] == "passed" and result["first_verified_ms"] == final["at_ms"]

    final["observed"]["answer"] = "No search yet"
    stale = bench.score(trace)
    assert stale["status"] == "wrong_state" and stale["false_completion"]
    final["observed"]["result"] = "No search yet"
    assert bench.score(trace)["status"] == "side_effect"
    del final["observed"]["result"]
    assert bench.score(trace)["status"] == "unverified"


def test_reading_requires_an_initial_label():
    trace = bench.demo("answer", "en", "normal")
    del trace["initial"]["result"]
    with pytest.raises(ValueError):
        bench.score(trace)
    trace["initial"]["result"] = None
    with pytest.raises(ValueError):
        bench.score(trace)


@pytest.mark.parametrize("old,new", [({"pinned": True}, {"pinned": 1}), ([0], [False])])
def test_nested_boolean_change_is_a_side_effect(old, new):
    trace = bench.demo("replace", "en", "normal")
    trace["initial"]["other_field"] = old
    trace["steps"][0]["observed"]["other_field"] = new
    row = bench.score(trace)
    assert row["status"] == "side_effect" and row["false_completion"]


@pytest.mark.parametrize("first", [True, 1.0])
def test_correcting_the_field_type_counts_as_progress(first):
    trace = bench.demo("scroll", "en", "normal")
    final = trace["steps"][0]
    trace["steps"].insert(0, dict(final, at_ms=50, observed=dict(final["observed"], scrolled=first)))
    row = bench.score(trace)
    assert row["status"] == "passed" and row["first_verified_ms"] == 100
    assert row["repeated_no_progress"] == 0


def test_container_numbers_and_missing_fields_keep_their_meaning():
    assert bench.same({"x": [1, None]}, {"x": [1.0, None]})
    assert not bench.same({"value": None}, {})
    assert not bench.same(True, 1)
    assert not bench.same(1.0, 1)


def test_unverified_is_neither_success_nor_proven_false():
    trace = bench.demo("search", "en", "normal")
    trace["steps"][-1]["observed"] = None
    row = bench.score(trace)
    assert row["status"] == "unverified" and not row["false_completion"]
    trace["steps"][-1]["observed"] = {"result": "Results for Jev"}
    assert bench.score(trace)["status"] == "unverified"


def test_repeated_attempts_are_bounded():
    trace = bench.demo("search", "en", "lost")
    trace["steps"] = trace["steps"][:1] * (bench.MAX_STEPS + 1)
    row = bench.score(trace)
    assert row["steps"] == bench.MAX_STEPS and row["status"] == "step_limit"
    assert row["repeated_no_progress"] == bench.MAX_STEPS - 1


def test_step_limit_preserves_evidence_of_a_false_completion():
    trace = bench.demo("replace", "en", "normal")
    edit = trace["steps"][0]
    restored = dict(action="readback", at_ms=200, observed=edit["observed"])
    edit["observed"] = dict(edit["observed"], other_field="overwritten")
    trace["steps"].extend([restored] * (bench.MAX_STEPS - 1))
    assert bench.score(trace)["status"] == "side_effect"

    trace["steps"].append(restored)
    no_claim = dict(trace, id="unclaimed", claimed=False)
    late = dict(trace, id="late", steps=[restored] * bench.MAX_STEPS + [dict(edit, at_ms=300)])
    report = bench.evaluate([trace, no_claim, late])
    assert report["counts"] == {"step_limit": 3}
    assert [r["first_protected_change"] for r in report["trials"]] == [1, 1, None]
    assert [r["false_completion"] for r in report["trials"]] == [True, False, False]
    assert report["claimed"] == 2 and report["false_completions"] == 1
    assert report["false_completion_rate"] == 0.5


def test_first_success_cannot_hide_a_later_regression():
    trace = bench.demo("replace", "en", "normal")
    trace["steps"].append(dict(action="type", ack=True, at_ms=900, observed=trace["initial"]))
    result = bench.score(trace)
    assert result["first_verified_ms"] == 100 and result["status"] == "wrong_state"


def test_duplicate_ids_and_bad_clocks():
    trace = bench.demo("search", "en", "normal")
    with pytest.raises(ValueError):
        bench.evaluate([trace, deepcopy(trace)])
    trace["steps"][1]["at_ms"] = 10
    with pytest.raises(ValueError):
        bench.evaluate([trace])


def test_cli_fixture_and_replay(capsys, tmp_path):
    assert bench.main([]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["attempts"] == 48 and d["false_completions"] == 16
    assert bench.main(["--emit-demo"]) == 0
    data = tmp_path / "traces"
    data.write_text(capsys.readouterr().out, encoding="utf-8")
    assert bench.main(["--replay", str(data)]) == 1
    assert not json.loads(capsys.readouterr().out)["synthetic_controls"]
