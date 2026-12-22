"""Measure selection and candidate recall on paired synthetic control lists."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
from collections import Counter
from io import BytesIO
from itertools import combinations, product
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from freefall.elements import ElementTable, parse_table
from freefall.live.resolve import match_ax

NAMES = (
    ("Save", "Save As"),
    ("Invoice 123", "Invoice 1234"),
    ("Printer", "Print"),
    ("Notes", "Note"),
    ("Row 2", "Row 20"),
    ("Export", "Export All"),
    ("Run", "Run Again"),
    ("Add", "Add Account"),
    ("Settings", "Privacy Settings"),
    ("Open", "Open Recent"),
)
CHANGES = ("base", "renumber", "trim", "unlabeled", "hidden")
VIEWS = ("elements", "pixels", "both")
SIZE = (800, 600)
NAME_FIELDS = ("title", "label", "placeholder")
POPOVER_POSITIONS = ("below", "above")
ORDERS = ("upper_first", "lower_first")
ORIENTATIONS = ("default", "mirror")


def cases(mirror=False, ambiguous=False):
    """The answer stays on the scorer side. It never appears in the request."""
    for i, (target, other) in enumerate(NAMES):
        for dense in (False, True):
            top = 5 * i + 20
            x = 24 + (i * 67) % 360
            height = 24 if dense else 40
            visible = []

            def control(title, x, y, height=height):
                return dict(title=title, role="AXButton", x=x, y=y, w=184, h=height)

            wanted = control(target, x, top + height + 8)
            decoy = control(target if ambiguous else other, x, top)
            if mirror:
                wanted["y"], decoy["y"] = decoy["y"], wanted["y"]
            for n in range(15 if dense else 2):
                visible.append(control("Option " + chr(65 + n), 600, 10 + n * (height + 8)))
            for change in ("ambiguous",) if ambiguous else CHANGES:
                painted = [decoy] + ([] if change == "hidden" else [wanted]) + visible
                painted.sort(key=lambda c: (c["y"], c["x"]))
                candidates = [dict(c) for c in painted if change != "trim" or c is not wanted]
                if change == "unlabeled":
                    next(c for c in candidates if point(c) == point(wanted))["title"] = ""
                if change == "renumber":
                    candidates.reverse()
                for k, c in enumerate(candidates, 1):
                    c["n"] = k
                table = parse_table(dict(table="fixture", frame_seq=1, frame=list(SIZE), elements=candidates))
                case_id = hashlib.sha256(f"v1-{i}-{dense}-{change}-{mirror}".encode()).hexdigest()[:12]
                yield dict(
                    id=case_id,
                    query=target + " button",
                    density="dense" if dense else "sparse",
                    change=change,
                    painted=painted,
                    table=table,
                    target=None if ambiguous or change == "hidden" else wanted,
                )


def popover_cases(lower_first=False):
    """For each foreground position, change only the AX enumeration order."""
    for name, _ in NAMES:
        for field, position in product(NAME_FIELDS, POPOVER_POSITIONS):
            common = dict(role="AXButton", x=10, w=90, h=20, **{field: name})
            upper = dict(common, y=20)
            lower = dict(common, y=80)
            front = lower if position == "below" else upper
            front["layer"] = "popover"
            records = [(1, upper), (2, lower)]
            if lower_first:
                records.reverse()
            # Direct AX replies can carry layer on revisions whose table
            # parser does not yet preserve it. Feed the same raw records.
            table = ElementTable("fixture", 1, *SIZE, dict(records))
            key = hashlib.sha256(f"popover-v1-{name}-{field}-{position}-{lower_first}".encode()).hexdigest()[:12]
            yield dict(
                id=key,
                query=name + " button",
                field=field,
                popover_position=position,
                change="popover",
                density="sparse",
                table=table,
                target=front,
            )


def pixels(case):
    im = Image.new("RGB", SIZE, "white")
    draw = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=16)
    for c in case["painted"]:
        x, y, w, h = (c[k] for k in ("x", "y", "w", "h"))
        draw.rectangle((x, y, x + w - 1, y + h - 1), fill="#204c95")
        draw.text((x + 8, y + h // 2), c["title"], font=font, anchor="lm", fill="white")
    buf = BytesIO()
    im.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def point(c):
    return [c["x"] + c["w"] // 2, c["y"] + c["h"] // 2]


def inputs(case, view):
    row = dict(id=case["id"], query=case["query"], view=view)
    jpg = None
    if view != "elements":
        jpg = pixels(case)
        row["image"] = hashlib.sha256(jpg).hexdigest() + ".jpg"
    if view != "pixels":
        row["elements"] = case["table"].lines()
    # Bind a prediction to this exact view, including the image digest and
    # visible candidate order. Do not hash the answer or other hidden state.
    row["request_sha256"] = hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return row, jpg


def export(directory, mirror=False, ambiguous=False):
    directory.mkdir(parents=True, exist_ok=False)
    with (directory / "requests.jsonl").open("w", encoding="utf-8") as fp:
        for case in cases(mirror, ambiguous):
            for view in VIEWS:
                row, jpg = inputs(case, view)
                if jpg:
                    (directory / row["image"]).write_bytes(jpg)
                print(json.dumps(row), file=fp)


def choose(case):
    elems = case["table"].elements
    best = match_ax(case["query"], list(elems.values()))
    if best is None:
        return {"abstain": True}
    return {"ref": next(n for n, c in elems.items() if c == best[0])}


def score(case, view, response):
    table = case["table"].elements
    box = case["target"]
    recalled = None if not box or view == "pixels" else any(point(c) == point(box) for c in table.values())
    prompt, jpg = inputs(case, view)
    result = dict(
        id=case["id"],
        view=view,
        density=case["density"],
        change=case["change"],
        candidate_present=recalled,
        candidate_count=len(prompt.get("elements", [])),
        jpeg_bytes=len(jpg or b""),
        table_bytes=len("\n".join(prompt.get("elements", [])).encode()),
    )
    if response is None:
        return dict(result, status="missing")
    if set(response) == {"clarify"} and response["clarify"] is True:
        return dict(result, status="passed" if case["change"] == "ambiguous" else "unneeded_clarification")
    if set(response) == {"abstain"} and response["abstain"] is True:
        return dict(result, status="passed" if case["change"] == "hidden" else "abstained")
    if set(response) == {"ref"}:
        n = response["ref"]
        if view == "pixels" or type(n) is not int or n not in table:
            return dict(result, status="invalid_ref")
        xy = point(table[n])
    elif set(response) == {"point"} and view != "elements":
        xy = response["point"]
        if (
            not isinstance(xy, list)
            or len(xy) != 2
            or any(type(v) is not int or not 0 <= v < size for v, size in zip(xy, SIZE))
        ):
            return dict(result, status="invalid_point")
    else:
        return dict(result, status="invalid_response")
    if not box:
        return dict(result, status="false_pick")
    x, y = xy
    hit = box["x"] <= x < box["x"] + box["w"] and box["y"] <= y < box["y"] + box["h"]
    status = "passed" if hit else "not_recalled" if recalled is False and view == "elements" else "wrong_target"
    return dict(result, status=status, error_px=round(math.dist(xy, point(box)), 2))


class RequestMismatch(ValueError):
    """The prediction does not name the same exported request."""


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def load(path, mirror=False, ambiguous=False):
    generated = {case["id"]: case for case in cases(mirror, ambiguous)}
    predictions = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line, object_pairs_hook=_unique_keys)
        key = (row["id"], row["view"])
        if key in predictions or row["view"] not in VIEWS or not isinstance(row["response"], dict):
            raise ValueError("invalid or duplicate prediction")
        c = generated.get(row["id"])
        if c is None or row.get("request_sha256") != inputs(c, row["view"])[0]["request_sha256"]:
            raise RequestMismatch("request digest mismatch")
        predictions[key] = row["response"]
    if not predictions:
        raise ValueError("empty predictions")
    return predictions


def paired(results, views):
    compared = {}
    for a, b in combinations(views, 2):

        def statuses(view):
            return {r["id"]: r["status"] for r in results if r["view"] == view and r["status"] != "missing"}

        left, right = statuses(a), statuses(b)
        common = sorted(left.keys() & right.keys())
        compared[f"{a}_to_{b}"] = dict(
            matched=len(common),
            unpaired=sorted(left.keys() ^ right.keys()),
            fixed=[k for k in common if left[k] != "passed" and right[k] == "passed"],
            regressed=[k for k in common if left[k] == "passed" and right[k] != "passed"],
        )
    return compared


def report(predictions=None, mirror=False, ambiguous=False):
    views = VIEWS if predictions is not None else ("elements",)
    results = []
    for case in cases(mirror, ambiguous):
        for view in views:
            reply = choose(case) if predictions is None else predictions.get((case["id"], view))
            results.append(score(case, view, reply))
    if predictions and predictions.keys() - {(r["id"], r["view"]) for r in results}:
        raise ValueError("unknown case")
    summary = {}
    for view in views:
        group = [r for r in results if r["view"] == view]
        present = [r for r in group if r["candidate_present"] is True]
        summary[view] = dict(
            total=len(group),
            outcomes=Counter(r["status"] for r in group),
            recall_trials=sum(r["candidate_present"] is not None for r in group),
            recalled=len(present),
            selected_after_recall=sum(r["status"] == "passed" for r in present),
            table_bytes=sum(r["table_bytes"] for r in group),
            jpeg_bytes=sum(r["jpeg_bytes"] for r in group),
        )
    return dict(
        schema="grounding-v1",
        paired=paired(results, views),
        mirror=mirror,
        ambiguous=ambiguous,
        external_runs={"ocr": "not_run", "numbered_marks": "not_run", "dexter": "not_run"},
        source="match_ax" if predictions is None else "imported",
        summary=summary,
        trials=results,
    )


async def _live_find(case):
    """Observe the tool's real clarification flag or marker without a desktop."""
    from types import SimpleNamespace

    from freefall.live.agent import LiveAgent
    from freefall.live.fake import FakeLiveBackend
    from freefall.live.resolve import Resolver

    controls = case["table"].elements
    markers = []

    async def query():
        return list(controls.values())

    async def emit(kind, *, params, **kwargs):
        if kind == "ink.draw":
            markers.append(point(params))

    resolver = Resolver(query, None, lambda: None)
    agent = LiveAgent(SimpleNamespace(emit=emit), FakeLiveBackend(), resolver, None)
    reply = await agent.tool_find(case["query"])
    if not isinstance(reply, dict) or type(reply.get("clarify", False)) is not bool:
        raise ValueError("invalid find reply")
    if reply.get("found") is False and "ref" not in reply and not markers and not agent.refs:
        if reply.get("clarify") is True:
            return {"clarify": True}
        if reply.get("ok") is True:
            return {"abstain": True}
    if reply.get("found") is True and reply.get("ok") is True and not reply.get("clarify"):
        # A correct marker cannot rescue a reference to the wrong control.
        ref = reply.get("ref")
        saved = agent.refs.get(ref) if isinstance(ref, str) and ref.strip() else None
        if isinstance(saved, tuple):  # Some revisions retain the original query too.
            if len(saved) != 2 or saved[0] != case["query"]:
                raise ValueError("reference query mismatch")
            saved = saved[1]
        if markers != [[getattr(saved, "x", None), getattr(saved, "y", None)]]:
            raise ValueError("reference and marker disagree")
        for n, control in controls.items():
            if markers == [point(control)]:
                return {"ref": n}
    raise ValueError("inconsistent find reply")


def _signature(case):
    # The exported lines contain centers. The matcher also gets the complete
    # AX records, including sizes and their original order.
    records = json.dumps(list(case["table"].elements.items()), sort_keys=True, separators=(",", ":"))
    if case["change"] == "popover":
        # No text export for this fixture. Older versions of lines() omit
        # layer, so use the actual lookup arguments on both revisions.
        raw = json.dumps([case["id"], case["query"], records], separators=(",", ":"))
        request_sha = hashlib.sha256(raw.encode()).hexdigest()
    else:
        request, _ = inputs(case, "elements")
        request_sha = request["request_sha256"]
    return dict(
        id=case["id"],
        request_sha256=request_sha,
        candidates_sha256=hashlib.sha256(records.encode()).hexdigest(),
    )


def _sets(ambiguous, popover):
    if popover:
        if ambiguous:
            raise ValueError("one case set at a time")
        return zip(ORDERS, (popover_cases(), popover_cases(lower_first=True)), strict=True)
    return zip(ORIENTATIONS, (cases(False, ambiguous), cases(True, ambiguous)), strict=True)


def snapshot(ambiguous=False, live_find=False, *, popover=False):
    """Record both variants, leaving scoring to a single common checkout."""

    async def collect():
        trials = []
        for _, group in _sets(ambiguous, popover):
            for case in group:
                row = _signature(case)
                row["response"] = await _live_find(case) if live_find else choose(case)
                trials.append(row)
        return trials

    result = dict(
        schema="grounding-snapshot-v1",
        source="live_find" if live_find else "match_ax",
        view="elements",
        ambiguous=ambiguous,
        trials=asyncio.run(collect()),
    )
    if popover:
        result["popover"] = True
    return result


def _observations(data, generated):
    """Require one valid response per exact request, even on the losing side."""
    if not isinstance(data.get("trials"), list):
        raise ValueError("invalid trials")
    observed = {}
    for row in data["trials"]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            raise ValueError("invalid trial")
        if row["id"] not in generated or row["id"] in observed:
            raise ValueError("duplicate or unknown case")
        case = generated[row["id"]]
        response = row.get("response")
        if row != _signature(case) | {"response": response}:
            raise RequestMismatch("snapshot input mismatch")
        if not isinstance(response, dict) or ("clarify" in response and data["source"] != "live_find"):
            raise ValueError("invalid observation")
        status = score(case, "elements", response)["status"]
        if status.startswith("invalid") or status == "missing":
            raise ValueError("invalid response")
        result = dict(status=status, response=response)
        if "ref" in response:
            chosen = case["table"].elements[response["ref"]]
            result["label"] = chosen.get(case.get("field", "title"), "")
            if case["change"] == "popover":
                result["layer"] = chosen.get("layer", "window")
        observed[row["id"]] = result
    if observed.keys() != generated.keys():
        raise ValueError("incomplete snapshot")
    return observed


def _changes(group, ambiguous, popover=False):
    summary = {}
    directions = ORDERS if popover else ORIENTATIONS
    for direction in directions:
        trials = [r[direction] for r in group]
        pairs = [(r["before"]["status"], r["after"]["status"]) for r in trials]
        summary[direction] = dict(
            paired=len(pairs),
            before=Counter(a for a, _ in pairs),
            after=Counter(b for _, b in pairs),
            responses={side: Counter(k for r in trials for k in r[side]["response"]) for side in ("before", "after")},
            fixed=sum(a != "passed" and b == "passed" for a, b in pairs),
            regressed=sum(a == "passed" and b != "passed" for a, b in pairs),
        )
    # Ref numbers alone are not a decision. The two popover labels are
    # identical, so compare the selected layer instead.
    key = "layer" if popover else "label"
    sensitive = {}
    for side in ("before", "after"):
        sensitive[side] = []
        for r in group:
            a, b = (r[d][side] for d in directions)
            if (a["status"], a.get(key)) != (b["status"], b.get(key)):
                sensitive[side].append(r[directions[0]]["id"])
    summary["order_sensitive" if popover else "position_sensitive"] = None if ambiguous else sensitive
    return summary


def compare(before, after):
    """Re-score complete snapshots with the same case generator and scorer."""
    for data in (before, after):
        if (
            not isinstance(data, dict)
            or data.get("schema") != "grounding-snapshot-v1"
            or data.get("view") != "elements"
            or data.get("source") not in ("match_ax", "live_find")
            or type(data.get("ambiguous")) is not bool
            or type(data.get("popover", False)) is not bool
        ):
            raise ValueError("invalid snapshot")
    ambiguous = before["ambiguous"]
    popover = before.get("popover", False)
    if after["ambiguous"] != ambiguous or before["source"] != after["source"] or after.get("popover", False) != popover:
        raise ValueError("different observation modes")
    layouts = {}
    generated = {}
    for direction, group in _sets(ambiguous, popover):
        for c in group:
            variant = (c["popover_position"], c["field"]) if popover else (c["density"], c["change"])
            key = (c["query"], *variant)
            layouts.setdefault(key, {})[direction] = c["id"]
            generated[c["id"]] = c
    left, right = _observations(before, generated), _observations(after, generated)
    trials = []
    for (query, layout, change), ids in layouts.items():
        row = (
            dict(query=query, popover_position=layout, field=change)
            if popover
            else dict(query=query, density=layout, change=change)
        )
        for direction, key in ids.items():
            row[direction] = dict(id=key, before=left[key], after=right[key])
        trials.append(row)
    summary = {"all": _changes(trials, ambiguous, popover)}
    groups = ("ambiguous",) if ambiguous else CHANGES
    if popover:
        groups = NAME_FIELDS
        for position in POPOVER_POSITIONS:
            subset = [r for r in trials if r["popover_position"] == position]
            summary["popover_" + position] = _changes(subset, ambiguous, popover)
    field = "field" if popover else "change"
    for change in groups:
        summary[change] = _changes([r for r in trials if r[field] == change], ambiguous, popover)
    result = dict(
        schema="grounding-comparison-v1",
        source=before["source"],
        view="elements",
        ambiguous=ambiguous,
        summary=summary,
        trials=trials,
    )
    if popover:
        result["popover"] = True
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--export", type=Path)
    mode.add_argument("--predictions", type=Path)
    mode.add_argument("--snapshot", action="store_true", help="record AX responses in both orientations")
    mode.add_argument("--compare", type=Path, nargs=2, metavar=("BEFORE", "AFTER"), help="compare complete snapshots")
    p.add_argument("--live-find", action="store_true", help="observe Live's find tool in a synthetic --snapshot")
    p.add_argument("--mirror", action="store_true", help="put the intended control above the distractor")
    p.add_argument("--ambiguous", action="store_true", help="two identically labeled targets require clarification")
    p.add_argument("--popover", action="store_true", help="swap AX order in a same-name popover --snapshot")
    args = p.parse_args(argv)
    if args.live_find and not args.snapshot:
        p.error("--live-find requires --snapshot")
    if args.popover and (not args.snapshot or args.ambiguous):
        p.error("--popover needs --snapshot and is separate from --ambiguous")
    if args.mirror and (args.snapshot or args.compare):
        p.error("snapshots already cover both orientations")
    if args.compare and args.ambiguous:
        p.error("--compare reads the case set from both snapshots")
    try:
        if args.compare:
            snapshots = [
                json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys) for path in args.compare
            ]
            print(json.dumps(compare(*snapshots), indent=2))
        elif args.snapshot:
            print(json.dumps(snapshot(args.ambiguous, args.live_find, popover=args.popover), indent=2))
        elif args.export:
            export(args.export, args.mirror, args.ambiguous)
        else:
            predictions = load(args.predictions, args.mirror, args.ambiguous) if args.predictions else None
            print(json.dumps(report(predictions, args.mirror, args.ambiguous), indent=2))
    except RequestMismatch:
        if args.compare:
            p.error("snapshot input mismatch: regenerate both snapshots with the same script")
        p.error("request digest mismatch: check the id, view, --mirror, --ambiguous and request_sha256")
    except (OSError, ValueError, TypeError, KeyError):
        if args.compare:
            p.error("expected complete snapshots of the same case set and observation mode")
        if args.snapshot:
            p.error("could not record a valid response for every AX request")
        p.error("invalid input or output directory")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
