"""scripts/dmg_brain.py on an Intel Mac: its own pinned runtime, the same hash
lock, and cryptography (no Intel wheel on PyPI) built from the locked sdist."""

from __future__ import annotations

import importlib.util
import plistlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(monkeypatch, arch: str | None):
    if arch is None:
        monkeypatch.delenv("FREEFALL_DMG_ARCH", raising=False)
        monkeypatch.setattr(sys, "platform", "linux")  # not a Mac: the Apple silicon pins
    else:
        monkeypatch.setenv("FREEFALL_DMG_ARCH", arch)
    spec = importlib.util.spec_from_file_location(f"dmg_brain_{arch}", ROOT / "scripts" / "dmg_brain.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("arch, triple", [("arm64", "aarch64"), ("x86_64", "x86_64"), (None, "aarch64")])
def test_each_architecture_has_its_own_pinned_runtime(monkeypatch, arch, triple):
    dmg = load(monkeypatch, arch)
    assert dmg.RUNTIME["asset"] == f"cpython-3.13.18+20261124-{triple}-apple-darwin-install_only_stripped.tar.gz"
    assert dmg.INTEL == (arch == "x86_64") and dmg.RUNTIME_URL.endswith(dmg.RUNTIME["asset"].replace("+", "%2B"))
    assert len({r["sha256"] for r in dmg.RUNTIMES.values()}) == 2
    assert {r["python"] for r in dmg.RUNTIMES.values()} == {dmg.RUNTIME["python"]}


def test_the_intel_build_takes_cryptography_out_of_the_wheel_lock_and_nothing_else(monkeypatch):
    dmg = load(monkeypatch, "x86_64")
    text = dmg.LOCK.read_text(encoding="utf-8")
    lock = dmg.parse_lock(text)
    block = dmg.lock_block(text, dmg.SOURCE_BUILT)
    # The sdist is built with the same pin and hashes as the lock holds.
    assert dmg.parse_lock(block) == {"cryptography": lock["cryptography"]}
    rest = dmg.parse_lock(text.replace(block, ""))
    assert set(rest) == set(lock) - {"cryptography"} and all(rest[n] == lock[n] for n in rest)
    assert dmg.lock_block(text, "no-such-package") == ""
    # Its build backend is pinned by hash too; cffi and setuptools come from the lock.
    backend = dmg.parse_lock(dmg.BUILD_LOCK.read_text(encoding="utf-8"))
    assert list(backend) == ["maturin"] and backend["maturin"][1]
    assert {"cffi", "pycparser", "setuptools"} <= set(lock)


def test_only_the_intel_brain_may_create_executable_memory(monkeypatch, tmp_path):
    for arch, wanted in (("arm64", False), ("x86_64", True)):
        dmg = load(monkeypatch, arch)
        for adhoc in (True, False):
            ents = plistlib.loads(dmg.brain_entitlements(adhoc, tmp_path / arch).read_bytes())
            assert ents.get(dmg.INTEL_FFI_ENTITLEMENT, False) is wanted
            assert ents.get("com.apple.security.cs.disable-library-validation", False) is adhoc


def test_local_development_signing_keeps_library_validation(monkeypatch, tmp_path):
    dmg = load(monkeypatch, "x86_64")
    plan = dmg.plan({"FREEFALL_LOCAL_DEVELOPMENT_ID": "local-id"})
    assert plan["mode"] == "local" and plan["identity"] == "local-id"
    assert "--timestamp=none" in dmg.codesign_args("local-id", local=True)
    assert "--timestamp" in dmg.codesign_args("release-id")
    entitlements = plistlib.loads(dmg.brain_entitlements(False, tmp_path).read_bytes())
    assert not entitlements.get("com.apple.security.cs.disable-library-validation", False)
    with pytest.raises(SystemExit):
        dmg.plan({"FREEFALL_LOCAL_DEVELOPMENT_ID": "local-id", "FREEFALL_NOTARY_PROFILE": "release"})
