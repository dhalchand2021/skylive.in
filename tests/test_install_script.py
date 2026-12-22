"""The one-line installer (install.sh served by the website).

Runs the real script against a fake release folder (file:// URL) with a good
hash, a bad hash and a missing entry. A bad or missing hash must fail and
install nothing. No network, no sudo, nothing outside tmp_path."""

import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# Dev tree: the website source; exported tree: the website itself.
CANDIDATES = [ROOT / "scripts" / "public" / "site" / "install.sh", ROOT / "docs" / "install.sh"]
SCRIPT = next((p for p in CANDIDATES if p.exists()), None)
if SCRIPT is None:
    pytest.skip("install.sh not present", allow_module_level=True)

IS_MAC = sys.platform == "darwin" and shutil.which("hdiutil") is not None
DMG = "Freefall-macOS.dmg"
APPIMAGE = "Freefall-linux-x86_64.AppImage"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_sums(release: Path, entries: dict[str, str]) -> None:
    (release / "SHA256SUMS").write_text("".join(f"{h}  {n}\n" for n, h in entries.items()), encoding="utf-8")


# Tools install.sh actually runs. Linked into a temp bin so PATH never
# includes the host's `gh` (or any other extra tool).
_INSTALLER_TOOLS = (
    "sh",
    "curl",
    "sha256sum",
    "shasum",
    "awk",
    "mktemp",
    "mkdir",
    "chmod",
    "mv",
    "rm",
    "uname",
    "cat",
)
_MAC_TOOLS = ("sw_vers", "hdiutil", "ditto", "xattr", "pgrep", "open")


def installer_tools(tmp_path: Path, fake_gh: str | None = None) -> str:
    """A PATH that is only a temp tool directory.

    The missing-`gh` case uses this directory with no `gh` at all. Other
    attestation cases drop a fake verifier in beside the real installer tools.
    """
    bindir = tmp_path / "test-tools"
    bindir.mkdir(exist_ok=True)
    names = list(_INSTALLER_TOOLS)
    if IS_MAC:
        names.extend(_MAC_TOOLS)
    for name in names:
        src = shutil.which(name)
        dest = bindir / name
        if src and not dest.exists() and not dest.is_symlink():
            try:
                dest.symlink_to(src)
            except OSError:
                shutil.copy2(src, dest)
    if fake_gh is not None:
        gh = bindir / "gh"
        gh.write_text("#!/bin/sh\n" + fake_gh, encoding="utf-8")
        gh.chmod(0o755)
    return str(bindir)


def run(tmp_path: Path, release: Path, dest: Path, **extra: str) -> subprocess.CompletedProcess:
    tmpdir = tmp_path / "t"
    tmpdir.mkdir(exist_ok=True)
    env = {
        # Controlled tool dir, no host `gh`: an authenticated one would call
        # the live attestation API on the fake release. Tests that exercise
        # gh pass a PATH from installer_tools(..., fake_gh=...).
        "PATH": installer_tools(tmp_path),
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmpdir),
        "FREEFALL_RELEASE_URL": release.as_uri(),
        "FREEFALL_INSTALL_DIR": str(dest),
        "FREEFALL_NO_OPEN": "1",
        **extra,
    }
    return subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=120)


def leftovers(tmp_path: Path) -> list[Path]:
    return list((tmp_path / "t").iterdir())


def mounted(tmp_path: Path) -> bool:
    """Is anything still mounted under the script's temp folder? (Checks mount
    points, not `hdiutil info`: macOS may attach a new DMG on its own to scan it.)"""
    table = subprocess.run(["mount"], capture_output=True, text=True).stdout
    t = tmp_path / "t"
    return str(t) in table or str(t.resolve()) in table


@pytest.fixture
def mac_release(tmp_path):
    """A release folder with a real DMG holding a tiny Freefall.app."""
    if not IS_MAC:
        pytest.skip("needs macOS hdiutil")
    src = tmp_path / "dmgroot"
    app = src / "Freefall.app" / "Contents"
    (app / "MacOS").mkdir(parents=True)
    (app / "Info.plist").write_bytes(
        plistlib.dumps(
            {"CFBundleIdentifier": "test.freefall.fake", "CFBundleExecutable": "Freefall", "CFBundleVersion": "9.9"}
        )
    )
    exe = app / "MacOS" / "Freefall"
    exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    exe.chmod(0o755)
    release = tmp_path / "release"
    release.mkdir()
    subprocess.run(
        [
            "hdiutil",
            "create",
            "-quiet",
            "-srcfolder",
            str(src),
            "-volname",
            "Freefall",
            "-format",
            "UDZO",
            "-ov",
            str(release / DMG),
        ],
        check=True,
        timeout=120,
    )
    yield release
    detach_images_under(tmp_path)


def detach_images_under(root: Path) -> None:
    """macOS sometimes attaches a freshly made DMG by itself (no mount point)
    to scan it. Detach any image of ours so the test leaves nothing behind."""
    out = subprocess.run(["hdiutil", "info", "-plist"], capture_output=True, timeout=30).stdout
    try:
        images = plistlib.loads(out).get("images", [])
    except Exception:
        return
    prefixes = (str(root), str(root.resolve()))
    for image in images:
        if str(image.get("image-path", "")).startswith(prefixes):
            devs = [e["dev-entry"] for e in image.get("system-entities", []) if "dev-entry" in e]
            if devs:
                subprocess.run(
                    ["hdiutil", "detach", "-force", "-quiet", min(devs, key=len)], capture_output=True, timeout=30
                )


@pytest.fixture
def linux_release(tmp_path):
    release = tmp_path / "release"
    release.mkdir()
    (release / APPIMAGE).write_bytes(b"\x7fELF fake appimage\n")
    return release


def test_shellcheck_clean():
    sc = shutil.which("shellcheck")
    if not sc:
        pytest.skip("shellcheck not installed")
    r = subprocess.run([sc, "-s", "sh", str(SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_script_runs_only_from_its_last_line():
    """A download cut short must run nothing: all work happens in main, called last."""
    lines = [ln for ln in SCRIPT.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines[-1] == 'main "$@"'
    assert not [ln for ln in lines if "sudo" in ln.split("#")[0]]


def test_good_hash_installs_the_app(tmp_path, mac_release):
    write_sums(mac_release, {DMG: sha256(mac_release / DMG)})
    dest = tmp_path / "Apps"
    r = run(tmp_path, mac_release, dest)
    assert r.returncode == 0, r.stdout + r.stderr
    plist = dest / "Freefall.app" / "Contents" / "Info.plist"
    assert plistlib.loads(plist.read_bytes())["CFBundleVersion"] == "9.9"
    assert os.access(dest / "Freefall.app" / "Contents" / "MacOS" / "Freefall", os.X_OK)
    assert "Checksum OK" in r.stdout
    assert not (dest / ".Freefall.app.installing").exists()
    assert not mounted(tmp_path) and not leftovers(tmp_path)


def test_good_hash_replaces_an_older_install(tmp_path, mac_release):
    write_sums(mac_release, {DMG: sha256(mac_release / DMG).upper()})  # case of the hex does not matter
    dest = tmp_path / "Apps"
    (dest / "Freefall.app" / "old").mkdir(parents=True)
    r = run(tmp_path, mac_release, dest)
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (dest / "Freefall.app" / "old").exists()
    assert (dest / "Freefall.app" / "Contents" / "Info.plist").exists()


@pytest.mark.parametrize("sums", ["bad", "missing", "malformed"])
def test_bad_or_missing_hash_installs_nothing(tmp_path, mac_release, sums):
    good = sha256(mac_release / DMG)
    if sums == "bad":
        write_sums(mac_release, {DMG: good[:-1] + ("0" if good[-1] != "0" else "1")})
    elif sums == "missing":
        write_sums(mac_release, {"Freefall-other.dmg": good})
    else:
        write_sums(mac_release, {DMG: good[:40]})
    dest = tmp_path / "Apps"
    r = run(tmp_path, mac_release, dest)
    assert r.returncode != 0
    assert "nothing was installed" in r.stderr
    assert not dest.exists() or not any(dest.iterdir())
    assert not mounted(tmp_path) and not leftovers(tmp_path)


def test_bad_hash_keeps_the_existing_install(tmp_path, mac_release):
    write_sums(mac_release, {DMG: "0" * 64})
    dest = tmp_path / "Apps"
    keep = dest / "Freefall.app" / "keep"
    keep.mkdir(parents=True)
    r = run(tmp_path, mac_release, dest)
    assert r.returncode != 0 and "checksum mismatch" in r.stderr
    assert keep.exists() and sorted(p.name for p in dest.iterdir()) == ["Freefall.app"]


def test_missing_release_fails(tmp_path):
    release = tmp_path / "empty"
    release.mkdir()
    dest = tmp_path / "Apps"
    r = run(tmp_path, release, dest, FREEFALL_OS="Linux", FREEFALL_ARCH="x86_64")
    assert r.returncode != 0 and "could not download" in r.stderr
    assert not dest.exists()


def test_attestation_verified_prints_the_identity(tmp_path, linux_release):
    write_sums(linux_release, {APPIMAGE: sha256(linux_release / APPIMAGE)})
    r = run(
        tmp_path,
        linux_release,
        tmp_path / "bin",
        FREEFALL_OS="Linux",
        FREEFALL_ARCH="x86_64",
        PATH=installer_tools(tmp_path, fake_gh="exit 0"),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Provenance verified" in r.stdout


def test_failed_attestation_installs_nothing(tmp_path, linux_release):
    """A tampered release: checksum matches but the asset does not attest —
    nothing may be installed, whatever the default mode."""
    write_sums(linux_release, {APPIMAGE: sha256(linux_release / APPIMAGE)})
    dest = tmp_path / "bin"
    r = run(
        tmp_path,
        linux_release,
        dest,
        FREEFALL_OS="Linux",
        FREEFALL_ARCH="x86_64",
        PATH=installer_tools(tmp_path, fake_gh="echo 'failed to verify' >&2; exit 1"),
    )
    assert r.returncode != 0
    assert "provenance verification failed" in r.stderr
    assert not (dest / "freefall").exists()


def test_unauthenticated_gh_warns_but_installs(tmp_path, linux_release):
    write_sums(linux_release, {APPIMAGE: sha256(linux_release / APPIMAGE)})
    dest = tmp_path / "bin"
    r = run(
        tmp_path,
        linux_release,
        dest,
        FREEFALL_OS="Linux",
        FREEFALL_ARCH="x86_64",
        PATH=installer_tools(tmp_path, fake_gh="echo 'error: gh auth login needed' >&2; exit 1"),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "unauthenticated" in r.stderr and (dest / "freefall").exists()


def test_unauthenticated_gh_is_fatal_in_strict_mode(tmp_path, linux_release):
    write_sums(linux_release, {APPIMAGE: sha256(linux_release / APPIMAGE)})
    dest = tmp_path / "bin"
    r = run(
        tmp_path,
        linux_release,
        dest,
        FREEFALL_OS="Linux",
        FREEFALL_ARCH="x86_64",
        FREEFALL_ATTESTATION="strict",
        PATH=installer_tools(tmp_path, fake_gh="echo 'gh auth login needed' >&2; exit 1"),
    )
    assert r.returncode != 0 and not (dest / "freefall").exists()


def test_no_gh_warns_and_installs(tmp_path, linux_release):
    write_sums(linux_release, {APPIMAGE: sha256(linux_release / APPIMAGE)})
    dest = tmp_path / "bin"
    r = run(
        tmp_path,
        linux_release,
        dest,
        FREEFALL_OS="Linux",
        FREEFALL_ARCH="x86_64",
        PATH=installer_tools(tmp_path),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "provenance not verified" in r.stderr and (dest / "freefall").exists()


def test_no_gh_is_fatal_in_strict_mode(tmp_path, linux_release):
    write_sums(linux_release, {APPIMAGE: sha256(linux_release / APPIMAGE)})
    dest = tmp_path / "bin"
    r = run(
        tmp_path,
        linux_release,
        dest,
        FREEFALL_OS="Linux",
        FREEFALL_ARCH="x86_64",
        FREEFALL_ATTESTATION="strict",
        PATH=installer_tools(tmp_path),
    )
    assert r.returncode != 0 and "gh is needed" in r.stderr and not (dest / "freefall").exists()


def test_attestation_off_skips_the_check(tmp_path, linux_release):
    write_sums(linux_release, {APPIMAGE: sha256(linux_release / APPIMAGE)})
    dest = tmp_path / "bin"
    r = run(
        tmp_path,
        linux_release,
        dest,
        FREEFALL_OS="Linux",
        FREEFALL_ARCH="x86_64",
        FREEFALL_ATTESTATION="off",
        PATH=installer_tools(tmp_path),
    )
    assert r.returncode == 0 and "provenance" not in r.stderr and (dest / "freefall").exists()


def test_linux_good_hash_installs_the_appimage(tmp_path, linux_release):
    write_sums(linux_release, {APPIMAGE: sha256(linux_release / APPIMAGE)})
    dest = tmp_path / "bin"
    r = run(tmp_path, linux_release, dest, FREEFALL_OS="Linux", FREEFALL_ARCH="x86_64")
    assert r.returncode == 0, r.stdout + r.stderr
    installed = dest / "freefall"
    assert installed.read_bytes() == (linux_release / APPIMAGE).read_bytes()
    assert os.access(installed, os.X_OK)
    assert not leftovers(tmp_path)


def test_linux_bad_hash_installs_nothing(tmp_path, linux_release):
    write_sums(linux_release, {APPIMAGE: "f" * 64})
    dest = tmp_path / "bin"
    r = run(tmp_path, linux_release, dest, FREEFALL_OS="Linux", FREEFALL_ARCH="x86_64")
    assert r.returncode != 0 and "checksum mismatch" in r.stderr
    assert not (dest / "freefall").exists() and not leftovers(tmp_path)


def test_linux_other_arch_is_refused(tmp_path, linux_release):
    r = run(tmp_path, linux_release, tmp_path / "bin", FREEFALL_OS="Linux", FREEFALL_ARCH="aarch64")
    assert r.returncode != 0 and "x86_64" in r.stderr


def test_windows_prints_the_msi_link(tmp_path, linux_release):
    r = run(tmp_path, linux_release, tmp_path / "x", FREEFALL_OS="MINGW64_NT-10.0")
    assert r.returncode == 0
    assert linux_release.as_uri() + "/Freefall-windows-x64.msi" in r.stdout
    assert not (tmp_path / "x").exists()


def test_unrendered_template_refuses_to_guess_a_repo(tmp_path):
    if "{{REPO_SLUG}}" not in SCRIPT.read_text(encoding="utf-8"):
        pytest.skip("rendered copy")
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "FREEFALL_OS": "Linux"}
    r = subprocess.run(["sh", str(SCRIPT)], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode != 0 and "unrendered template" in r.stderr
