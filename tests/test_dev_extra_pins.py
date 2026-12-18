"""The dev extra pins pytest's own requirements, so pip-audit sees them.

pyproject.toml says "Exact pins on purpose: this tool injects input into your
computer, so the dependency set is fixed and reviewed", and SECURITY.md says
"Pinned dependencies. Exact versions in pyproject.toml". The dev extra already
pins pytest's transitive closure by hand (iniconfig, packaging, pluggy,
pygments), so an unpinned one is an oversight, not a policy.

scripts/ci/gate.py pins only reads pyproject.toml, so anything missing here is
absent from the generated pins file too, and make ci-deps never audits it.
"""

from __future__ import annotations

import tomllib
from importlib.metadata import requires
from pathlib import Path

from packaging.markers import Marker
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parent.parent

# requires-python is ">=3.11", and CI runs macOS, Linux and Windows.
ENVS = [
    {"python_version": v, "python_full_version": v + ".0", "sys_platform": p, "platform_system": s, "extra": ""}
    for v in ("3.11", "3.12", "3.13")
    for p, s in (("darwin", "Darwin"), ("linux", "Linux"), ("win32", "Windows"))
]


def _declared() -> set[str]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    extra = data["project"]["optional-dependencies"]["dev"]
    return {Requirement(r.split(";", 1)[0].strip()).name.lower().replace("_", "-") for r in extra}


def _reachable(marker: Marker | None) -> bool:
    if marker is None:
        return True
    return any(marker.evaluate(env) for env in ENVS)


def test_every_requirement_of_the_dev_tools_is_pinned_here() -> None:
    declared = _declared()
    missing = []
    for tool in sorted(declared):
        for raw in requires(tool) or ():
            req = Requirement(raw)
            if req.marker is not None and "extra" in str(req.marker):
                continue  # an optional extra of that tool, which we do not install
            if not _reachable(req.marker):
                continue  # ruled out by requires-python or by the CI platforms
            name = req.name.lower().replace("_", "-")
            if name not in declared:
                missing.append(f"{tool} needs {raw!r}, not pinned in the dev extra")
    assert not missing, "\n".join(missing)


def test_the_pins_gate_would_emit_them() -> None:
    # Every dev pin must be an exact ==, or gate.py pins reports it instead of
    # writing the file pip-audit reads.
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    for raw in data["project"]["optional-dependencies"]["dev"]:
        spec = Requirement(raw.split(";", 1)[0].strip()).specifier
        assert len(spec) == 1 and next(iter(spec)).operator == "==", raw
