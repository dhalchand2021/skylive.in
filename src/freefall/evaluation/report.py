"""Reports built from evaluation traces. Pure and deterministic."""

from __future__ import annotations

from .model import SCHEMA, aggregate_scores, finalize_trace, score_trace


def build_report(
    traces: list[dict],
    *,
    mode: str = "scripted",
    seed: int = 1,
    fixtures: list[str] | None = None,
    replay_info: dict | None = None,
) -> dict:
    finalized = [finalize_trace(t) for t in traces]
    rows = []
    for trace in finalized:
        result = score_trace(trace)
        result.pop("recoveries", None)
        result["trace"] = trace
        rows.append(result)
    aggregate = aggregate_scores([{**score_trace(t)} for t in finalized], finalized)
    names = fixtures if fixtures is not None else list(dict.fromkeys(str(t.get("fixture")) for t in finalized))
    report: dict = {
        "schema": SCHEMA,
        "version": 1,
        "mode": mode,
        "seed": seed,
        "fixtures": names,
    }
    report.update(aggregate["scores"])
    report["scores"] = aggregate["scores"]
    report["counts"] = aggregate["counts"]
    report["runs"] = rows
    report["trace"] = {"version": 1, "runs": finalized}
    if replay_info is not None:
        report["replay"] = replay_info
    return report
