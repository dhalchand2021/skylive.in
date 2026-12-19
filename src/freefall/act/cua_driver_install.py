"""Pinned Cua Driver binary locator and checksum-verified opt-in installer.

Nothing downloads automatically unless the caller explicitly enables
`auto_install=True`. Lookup order:
1. Explicit binary path (`--cua-driver-path` / `cua_driver_path`).
2. `CUA_DRIVER_PATH` environment variable.
3. Previously installed pinned release under `<data_dir>/tools/cua-driver/<version>/`.
4. `cua-driver` executable found on `PATH`.
5. Optional HTTPS download of the pinned GitHub release archive, verified by
   exact byte count, SHA-256 digest, safe archive member checks, and atomic
   directory replacement.
"""

from __future__ import annotations

import hashlib
import os
import platform as _platform
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx

CUA_DRIVER_VERSION = "0.77.1"
CUA_DRIVER_REPO = "trycua/cua"
CUA_DRIVER_PATH_ENV = "CUA_DRIVER_PATH"

ALLOWED_DOWNLOAD_HOSTS = frozenset(
    {
        "github.com",
        "objects.githubusercontent.com",
        "release-assets.githubusercontent.com",
    }
)
MAX_ARCHIVE_ENTRIES = 1_000
MAX_REDIRECTS = 5
DOWNLOAD_TIMEOUT_S = 60.0


class CuaDriverInstallError(RuntimeError):
    """Raised when the Cua Driver binary cannot be located or safely installed."""


@dataclass(frozen=True)
class CuaDriverRelease:
    """One checksum-pinned Cua Driver release archive."""

    version: str
    archive_name: str
    archive_format: Literal["tar.gz", "zip"]
    url: str
    size_bytes: int
    sha256: str
    executable: str
    required_files: tuple[str, ...]


# Exact asset sizes and SHA-256 checksums from the public `cua-driver-rs-v0.77.1`
# release on trycua/cua (`checksums.txt` and `release-manifest.json`).
_ARCHIVES: dict[str, tuple[str, int, str]] = {
    "darwin-universal": (
        f"cua-driver-rs-{CUA_DRIVER_VERSION}-darwin-universal-binary.tar.gz",
        46_334_413,
        "d940c886dde0119a4dd64b29312f20487f596a394bc5b4673aae120ecd2b6743",
    ),
    "linux-x64": (
        f"cua-driver-rs-{CUA_DRIVER_VERSION}-linux-x86_64-binary.tar.gz",
        31_518_863,
        "9c3b9035e66ff4030c7d2b03e46d1922ae4797eaccfd3589919eda9899e24bde",
    ),
    "linux-arm64": (
        f"cua-driver-rs-{CUA_DRIVER_VERSION}-linux-arm64-binary.tar.gz",
        29_342_713,
        "0e4e655058b15b8d96b8b83eb961111c91fef151a0071bf044b2d766233d6caf",
    ),
    "win32-x64": (
        f"cua-driver-rs-{CUA_DRIVER_VERSION}-windows-x86_64-binary.zip",
        33_863_322,
        "4c2aeeac1e755e955a9f361be066b3c731438ab617344736199e7e8bb6961f7b",
    ),
    "win32-arm64": (
        f"cua-driver-rs-{CUA_DRIVER_VERSION}-windows-arm64-binary.zip",
        31_619_421,
        "64fc742762fdc4de218b15b85db8c4984943427b5d1ad0e4665e993a087b3ce1",
    ),
}


def _normalize_arch(machine: str) -> str | None:
    raw = machine.strip().lower()
    if raw in ("x86_64", "amd64", "x64"):
        return "x64"
    if raw in ("arm64", "aarch64"):
        return "arm64"
    return None


def release_for_host(
    plat: str | None = None,
    machine: str | None = None,
) -> CuaDriverRelease | None:
    """Return the pinned Cua Driver archive for `(plat, machine)`, or None if unsupported."""
    os_name = (plat if plat is not None else sys.platform).strip().lower()
    if os_name.startswith("linux"):
        os_name = "linux"
    arch = _normalize_arch(machine if machine is not None else _platform.machine())
    if arch is None:
        return None
    if os_name == "darwin":
        key = "darwin-universal"
    elif os_name in ("linux", "win32"):
        key = f"{os_name}-{arch}"
    else:
        return None
    entry = _ARCHIVES.get(key)
    if entry is None:
        return None
    archive_name, size_bytes, sha256 = entry
    is_win = os_name == "win32"
    required: tuple[str, ...]
    if is_win:
        required = ("cua-driver.exe", "cua-driver-uia.exe", "cua-cursor-theme.exe")
    elif os_name == "linux":
        required = ("cua-driver", "cua-cursor-theme", "wayland-helper/winrects@cua/extension.js")
    else:
        required = ("cua-driver", "cua-cursor-theme")
    return CuaDriverRelease(
        version=CUA_DRIVER_VERSION,
        archive_name=archive_name,
        archive_format="zip" if is_win else "tar.gz",
        url=f"https://github.com/{CUA_DRIVER_REPO}/releases/download/cua-driver-rs-v{CUA_DRIVER_VERSION}/{archive_name}",
        size_bytes=size_bytes,
        sha256=sha256,
        executable="cua-driver.exe" if is_win else "cua-driver",
        required_files=required,
    )


def _check_download_url(url: str, allowed_hosts: frozenset[str] = ALLOWED_DOWNLOAD_HOSTS) -> None:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or host not in allowed_hosts or parts.username or parts.password:
        raise CuaDriverInstallError(
            f"refused Cua Driver download from {parts.scheme}://{host or '?'}: "
            "downloads are restricted to GitHub over HTTPS"
        )


def _is_safe_relative(name: str) -> bool:
    if not name or name.startswith("/") or "\\" in name:
        return False
    stripped = name.rstrip("/")
    if not stripped:
        return False
    parts = stripped.split("/")
    return all(part not in ("", ".", "..") and ":" not in part for part in parts)


def _extract_tar(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    dest_resolved = destination.resolve()
    try:
        with tarfile.open(archive_path, "r:gz") as tf:
            members = tf.getmembers()
            if len(members) > MAX_ARCHIVE_ENTRIES:
                raise CuaDriverInstallError("Cua Driver archive contains too many entries")
            for member in members:
                if not (member.isreg() or member.isdir()) or not _is_safe_relative(member.name):
                    raise CuaDriverInstallError(f"Cua Driver archive contains unsafe entry {member.name!r}")
                target = (dest_resolved / member.name).resolve()
                if target != dest_resolved and dest_resolved not in target.parents:
                    raise CuaDriverInstallError(f"Cua Driver archive entry escapes destination: {member.name!r}")
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    raise CuaDriverInstallError(f"could not read archive entry {member.name!r}")
                with src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                mode = stat.S_IMODE(member.mode)
                if mode:
                    os.chmod(target, mode & 0o755)
    except (tarfile.TarError, OSError) as exc:
        raise CuaDriverInstallError(f"could not unpack Cua Driver tarball: {exc}") from exc


def _extract_zip(archive_path: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    dest_resolved = destination.resolve()
    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ARCHIVE_ENTRIES:
                raise CuaDriverInstallError("Cua Driver archive contains too many entries")
            for info in infos:
                # Reject encrypted entries or Unix symlinks stored in zip attributes.
                unix_mode = info.external_attr >> 16
                if (info.flag_bits & 0x1) != 0 or stat.S_ISLNK(unix_mode):
                    raise CuaDriverInstallError(f"Cua Driver archive contains unsafe entry {info.filename!r}")
                if not _is_safe_relative(info.filename):
                    raise CuaDriverInstallError(f"Cua Driver archive contains unsafe entry {info.filename!r}")
                target = (dest_resolved / info.filename).resolve()
                if target != dest_resolved and dest_resolved not in target.parents:
                    raise CuaDriverInstallError(f"Cua Driver archive entry escapes destination: {info.filename!r}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    except (zipfile.BadZipFile, OSError) as exc:
        raise CuaDriverInstallError(f"could not unpack Cua Driver zip: {exc}") from exc


def _download_verified(
    release: CuaDriverRelease,
    archive_path: Path,
    *,
    transport: httpx.BaseTransport | None = None,
    allowed_hosts: frozenset[str] = ALLOWED_DOWNLOAD_HOSTS,
) -> None:
    url = release.url
    _check_download_url(url, allowed_hosts)
    try:
        with httpx.Client(
            timeout=DOWNLOAD_TIMEOUT_S,
            follow_redirects=False,
            transport=transport,
            headers={"User-Agent": "Freefall-cua-driver-installer"},
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                with client.stream("GET", url) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise CuaDriverInstallError("Cua Driver download redirect was missing Location")
                        url = str(response.url.join(location))
                        _check_download_url(url, allowed_hosts)
                        continue
                    if response.status_code != 200:
                        raise CuaDriverInstallError(f"Cua Driver download failed with HTTP {response.status_code}")
                    digest = hashlib.sha256()
                    total = 0
                    with open(archive_path, "wb") as out:
                        for chunk in response.iter_bytes(65_536):
                            if not chunk:
                                continue
                            total += len(chunk)
                            if total > release.size_bytes:
                                raise CuaDriverInstallError(
                                    "Cua Driver download exceeded the pinned release byte size; nothing was installed"
                                )
                            digest.update(chunk)
                            out.write(chunk)
                    actual = digest.hexdigest()
                    if total != release.size_bytes or actual != release.sha256:
                        raise CuaDriverInstallError(
                            "Cua Driver download failed its size or SHA-256 check; nothing was installed"
                        )
                    return
            raise CuaDriverInstallError("too many redirects while downloading Cua Driver")
    except CuaDriverInstallError:
        raise
    except httpx.HTTPError as exc:
        raise CuaDriverInstallError(f"could not download Cua Driver: {exc}") from exc


def install_pinned_release(
    data_dir: str | Path,
    *,
    release: CuaDriverRelease | None = None,
    transport: httpx.BaseTransport | None = None,
    allowed_hosts: frozenset[str] = ALLOWED_DOWNLOAD_HOSTS,
) -> Path:
    """Download, verify and atomically unpack the pinned Cua Driver release."""
    rel = release if release is not None else release_for_host()
    if rel is None:
        raise CuaDriverInstallError(f"no pinned Cua Driver release for {sys.platform}-{_platform.machine()}")
    install_root = Path(data_dir).expanduser() / "tools" / "cua-driver"
    destination = install_root / rel.version
    executable = destination / rel.executable
    if executable.is_file():
        return executable

    install_root.mkdir(parents=True, exist_ok=True)
    # Stage on the same filesystem so publishing the verified directory is one rename.
    staging_dir = Path(tempfile.mkdtemp(prefix=".install-", dir=install_root))
    try:
        archive_path = staging_dir / rel.archive_name
        unpacked = staging_dir / "driver"
        _download_verified(rel, archive_path, transport=transport, allowed_hosts=allowed_hosts)
        if rel.archive_format == "zip":
            _extract_zip(archive_path, unpacked)
        else:
            _extract_tar(archive_path, unpacked)
        for req in rel.required_files:
            if not (unpacked / req).is_file():
                raise CuaDriverInstallError(f"Cua Driver archive is missing required file {req!r}")
        if not rel.executable.endswith(".exe"):
            exe_staged = unpacked / rel.executable
            exe_staged.chmod(exe_staged.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        if destination.exists():
            shutil.rmtree(destination)
        os.replace(unpacked, destination)
        for sibling in install_root.iterdir():
            if sibling.name != rel.version and not sibling.name.startswith(".install-"):
                if sibling.is_dir():
                    shutil.rmtree(sibling)
                else:
                    sibling.unlink(missing_ok=True)
        return executable
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)


def _validate_executable(path: Path, source: str) -> Path:
    resolved = path.expanduser()
    if not resolved.is_file():
        raise CuaDriverInstallError(f"{source} points to {resolved}, which is not an existing file")
    if sys.platform != "win32" and not os.access(resolved, os.X_OK):
        raise CuaDriverInstallError(f"{source} points to {resolved}, which is not executable")
    return resolved


def resolve_binary(
    *,
    explicit_path: str | Path | None = None,
    data_dir: str | Path | None = None,
    auto_install: bool = False,
    release: CuaDriverRelease | None = None,
    transport: httpx.BaseTransport | None = None,
    allowed_hosts: frozenset[str] = ALLOWED_DOWNLOAD_HOSTS,
) -> Path:
    """Locate the local `cua-driver` executable or optionally install the pinned release."""
    if explicit_path:
        return _validate_executable(Path(explicit_path), "cua_driver_path")

    env_path = os.environ.get(CUA_DRIVER_PATH_ENV, "").strip()
    if env_path:
        return _validate_executable(Path(env_path), CUA_DRIVER_PATH_ENV)

    rel = release if release is not None else release_for_host()
    if data_dir is not None and rel is not None:
        cached = Path(data_dir).expanduser() / "tools" / "cua-driver" / rel.version / rel.executable
        if cached.is_file():
            return cached

    on_path = shutil.which(rel.executable if rel is not None else "cua-driver")
    if on_path:
        return Path(on_path)

    if auto_install:
        if data_dir is None:
            raise CuaDriverInstallError("auto-install requires data_dir")
        return install_pinned_release(
            data_dir,
            release=rel,
            transport=transport,
            allowed_hosts=allowed_hosts,
        )

    raise CuaDriverInstallError(
        "cua-driver executable not found. Install cua-driver on PATH, set CUA_DRIVER_PATH / "
        "--cua-driver-path, or pass --cua-auto-install to download the checksum-verified release."
    )
