"""Regenerate the `act.plans` cases in lines_cases.json from current Python.

Mirrors the record side of the deleted scripts/parity recorder: same case
shape ({"in": ..., "out": ...}), same fields as
tests/test_lines_parity_fixture.py / act_parity.rs read back.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, "tests")

from freefall import commands as c  # noqa: E402
from freefall.act import events  # noqa: E402
from freefall.act.mapping import Mapping  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "clients/brain/lines/tests/fixtures/lines_cases.json"

fields = ("kind", "x", "y", "button", "click_state", "keycode", "key", "flags", "text", "dx", "dy", "ms")

NEW_CASES = [
    # (verb, args, held) — the emoji probe and the CRLF probe.
    (
        "type",
        {"text": "é" * 20 + "🙂" * 20 + "🙂" * 20 + "🙂" * 20 + "x"},
        ([], None),
    ),
    (
        "type",
        {"text": "a" * 19 + "\r\nb"},
        ([], None),
    ),
    (
        "press",
        {"keys": ["shift", "a"]},
        (["shift"], None),
    ),
]


def _jsonable(v):
    return json.loads(json.dumps(v, ensure_ascii=False))


def main():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    act = data["act"]
    assert len(act["plans"]) >= 40

    def run(case_in):
        held = events.HeldState(list(case_in["held"][0]), case_in["held"][1])
        m = None if case_in["m"] is None else Mapping(*case_in["m"])
        verb = case_in["verb"]
        try:
            if verb == "<release_all>":
                evs = events.release_all(held)
            else:
                evs = events.plan_events(c.Command(verb, dict(case_in["args"]), raw=""), m, held)
            got = {
                "events": [[getattr(e, f) for f in fields] for e in evs],
                "desc": [e.describe() for e in evs],
            }
        except ValueError as e:
            got = {"error": "ValueError", "message": str(e)}
        except (KeyError, TypeError, AttributeError):
            got = {"error": "invalid"}
        got["held"] = [held.keys, held.button, held.flags, held.describe()]
        return got

    # Refresh every recorded case's expected output from current Python…
    refreshed = 0
    for case in act["plans"]:
        fresh_out = _jsonable(run(case["in"]))
        if fresh_out != case["out"]:
            refreshed += 1
        case["out"] = fresh_out

    # …then append the new probes.
    probes = {
        (case["in"]["verb"], json.dumps(case["in"]["args"], sort_keys=True))
        for case in act["plans"]
        if case["in"]["m"] is None
    }
    fresh_cases = []
    for verb, args, (keys, button) in NEW_CASES:
        key = (verb, json.dumps(_jsonable(args), sort_keys=True))
        if key in probes:
            continue
        case_in = {"verb": verb, "args": _jsonable(args), "m": None, "held": [list(keys), button]}
        fresh_cases.append({"in": case_in, "out": _jsonable(run(case_in))})
    act["plans"] = act["plans"] + fresh_cases
    FIXTURE.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"plans: refreshed {refreshed} expectations, appended {len(fresh_cases)} -> {len(act['plans'])}")


if __name__ == "__main__":
    main()
