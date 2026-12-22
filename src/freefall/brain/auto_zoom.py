"""Resolve an explicit request for a closer view using the current overview only."""

import re

from .prompt import overview_tiles

_ZOOM = re.compile(r"\b(?:zoom(?:\s+in(?:to)?)?|magnify|take a closer look at)\b", re.I)
_NUMBER = re.compile(r"\b(?:monitor|display|screen)\s*(?:number\s*|#\s*)?(\d{1,2})\b", re.I)
_ROW = re.compile(r"^\s*(?:[-•]\s*)?(?:(?:monitor|screen|display)\s*#?\s*)?(\d{1,2})[.):\s-]+(.+)", re.I)
_PREFIX = re.compile(
    r"^(?:(?:on|to|at|the|a|an|one|monitor|display|screen|that|which|with|containing|showing|has|shows|contains)\s+)+",
    re.I,
)


def _target(request, answer):
    """Resolve a number or a unique, literal app name in a numbered description."""
    match = _ZOOM.search(request)
    if not match or re.search(
        r"\b(?:not|never|don't|dont|without|no)\s+(?:\w+\s+){0,2}$", request[: match.start()], re.I
    ):
        return None
    tail = request[match.end() :].strip(" .?!,:")
    if re.match(r"out\b", tail, re.I) or _ZOOM.search(tail):
        return None
    direct = _NUMBER.findall(tail)
    if direct:
        if len(direct) != 1 or re.search(r"\b(?:and|or)\s+#?\d", tail, re.I):
            return None
        return int(direct[0])
    name = _PREFIX.sub("", tail).casefold().strip(" .?!,:")
    name = re.split(r"\s+(?:and then|and read|and tell|and show)\s+", name)[0]
    name = re.sub(r"\s+(?:window|app|application)$", "", name)
    if len(name) < 3 or len(name) > 100 or name in {"one", "this", "that", "there", "out"}:
        return None
    label = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)")
    matches = set()
    for line in answer.casefold().replace("*", "").replace("\\n", "\n").splitlines():
        if not label.search(line) or re.search(r"\b(?:not|no|maybe|possibly|cannot|isn't)\b", line):
            continue
        numbers = _NUMBER.findall(line)
        row = _ROW.match(line)
        if row:
            numbers.append(row[1])
        matches.update(map(int, numbers))
    return matches.pop() if len(matches) == 1 else None


def automatic_inspect(request, answer, frame):
    """Never execute text from a model reply. Construct only a bounded inspect."""
    if frame.meta.get("display") != 0 or not frame.meta.get("adaptive_zoom"):
        return None
    number = _target(request, answer)
    if not number:
        return None
    tiles = overview_tiles(frame.meta.get("overview"), frame.width, frame.height)
    if not 1 <= number <= len(tiles):
        return None
    x, y, right, bottom = tiles[number - 1]
    return f"inspect {x} {y} {right - x + 1} {bottom - y + 1}"
