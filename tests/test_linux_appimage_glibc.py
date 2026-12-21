"""Guardrails for the Linux AppImage GLIBC baseline (#1899).

The shipped AppImage must be built on Ubuntu 22.04 (GLIBC 2.35) rather than
ubuntu-latest (Ubuntu 24.04 / GLIBC 2.39) so Ubuntu 22.04 LTS users can run it,
and CI/release builds must enforce FREEFALL_APPIMAGE_MAX_GLIBC=2.35."""

from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
BUILD_SCRIPT = ROOT / "clients" / "linux" / "packaging" / "build-appimage.sh"


def _job_block(workflow: str, job_name: str) -> str:
    text = (WORKFLOWS / workflow).read_text(encoding="utf-8")
    marker = f"\n  {job_name}:\n"
    assert marker in text, f"job {job_name!r} not found in {workflow}"
    after = text.split(marker, 1)[1]
    next_job = re.search(r"\n  [a-zA-Z0-9_-]+:\n", after)
    return after[: next_job.start()] if next_job else after


def test_release_appimage_pins_ubuntu_2204_and_glibc_ceiling():
    job = _job_block("release.yml", "appimage")
    assert "runs-on: ubuntu-22.04" in job
    assert "runs-on: ubuntu-latest" not in job
    assert 'FREEFALL_APPIMAGE_MAX_GLIBC: "2.35"' in job


def test_ci_linux_e2e_pins_ubuntu_2204_and_glibc_ceiling():
    job = _job_block("ci.yml", "linux-e2e")
    assert "runs-on: ubuntu-22.04" in job
    assert "runs-on: ubuntu-latest" not in job
    assert 'FREEFALL_APPIMAGE_MAX_GLIBC: "2.35"' in job


def test_build_appimage_enforces_max_glibc_when_configured():
    script = BUILD_SCRIPT.read_text(encoding="utf-8")
    start = script.index('if [ -n "${FREEFALL_APPIMAGE_MAX_GLIBC:-}" ]; then')
    end = script.index("\nfi\n", start) + 4
    block = script[start:end]
    assert "objdump -T" in block
    assert "GLIBC_" in block
    assert "if ! BAD_GLIBC=" in block
    assert "|| true" not in block
