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
    for v in ("3.11", "3.12", "3.13", "3.14")
    for p, s in (("darwin", "Darwin"), ("linux", "Linux"), ("win32", "Windows"))
]


def _declared() -> dict[str, Marker | None]:
    """Each dev pin by name, with the marker it is pinned under.

    Keeping the marker matters: a pin written for one platform does not cover
    a requirement needed on another, and dropping it at the semicolon made
    `colorama; sys_platform == "linux"` satisfy a Windows-only requirement
    (reported on the PR).
    """
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    out: dict[str, Marker | None] = {}
    for raw in data["project"]["optional-dependencies"]["dev"]:
        req = Requirement(raw)
        out[req.name.lower().replace("_", "-")] = req.marker
    return out


def _where(marker: Marker | None) -> frozenset[int]:
    """Which of ENVS the marker is true in, by index."""
    if marker is None:
        return frozenset(range(len(ENVS)))
    return frozenset(i for i, env in enumerate(ENVS) if marker.evaluate(env))


def test_every_requirement_of_the_dev_tools_is_pinned_here() -> None:
    declared = _declared()
    missing = []
    for tool in sorted(declared):
        for raw in requires(tool) or ():
            req = Requirement(raw)
            if req.marker is not None and "extra" in str(req.marker):
                continue  # an optional extra of that tool, which we do not install
            needed = _where(req.marker)
            if not needed:
                continue  # ruled out by requires-python or by the CI platforms
            name = req.name.lower().replace("_", "-")
            if name not in declared:
                missing.append(f"{tool} needs {raw!r}, not pinned in the dev extra")
                continue
            # The pin has to apply everywhere the requirement does, not just
            # somewhere. A win32-only pin does not cover a Linux requirement.
            gap = needed - _where(declared[name])
            if gap:
                where = ", ".join(sorted({f"{ENVS[i]['sys_platform']} py{ENVS[i]['python_version']}" for i in gap}))
                missing.append(f"{tool} needs {raw!r}, but the dev pin for {name} does not apply on: {where}")
    assert not missing, "\n".join(missing)


def test_the_colorama_pin_applies_exactly_where_pytest_needs_it() -> None:
    # The case this PR was opened for, pinned both ways round: the pin must
    # cover every environment pytest asks for colorama in, and a pin that
    # moved to another platform must fail rather than pass on this host.
    pytest_marker = next(
        Requirement(r).marker for r in (requires("pytest") or ()) if Requirement(r).name.lower() == "colorama"
    )
    needed = _where(pytest_marker)
    assert needed, "pytest no longer asks for colorama on any CI environment"
    assert needed <= _where(_declared()["colorama"])
    assert not (needed - _where(Marker("sys_platform == 'win32'")))
    assert needed - _where(Marker("sys_platform == 'linux'")) == needed


def test_the_pins_gate_would_emit_them() -> None:
    # Every dev pin must be an exact ==, or gate.py pins reports it instead of
    # writing the file pip-audit reads.
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    for raw in data["project"]["optional-dependencies"]["dev"]:
        spec = Requirement(raw.split(";", 1)[0].strip()).specifier
        assert len(spec) == 1 and next(iter(spec)).operator == "==", raw
