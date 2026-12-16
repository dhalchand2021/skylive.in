"""Per-user config and data locations for Freefall.

Windows uses the native roaming/local AppData directories while keeping older
dot-directory locations readable. POSIX defaults stay unchanged.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Mapping

APP_NAME = "Freefall"


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def _platform(platform: str | None) -> str:
    return sys.platform if platform is None else platform


def _path_from_env(value: str | os.PathLike[str]) -> Path:
    return Path(os.path.expandvars(os.fspath(value))).expanduser()


def _user_home(platform: str, env: Mapping[str, str], home: str | Path | None) -> Path:
    if home is not None:
        return _path_from_env(home)
    if platform == "win32":
        profile = env.get("USERPROFILE")
        if profile:
            return _path_from_env(profile)
        drive, path = env.get("HOMEDRIVE"), env.get("HOMEPATH")
        if drive and path:
            return _path_from_env(drive + path)
    posix_home = env.get("HOME")
    if posix_home:
        return _path_from_env(posix_home)
    return Path.home()


def _appdata_base(env: Mapping[str, str], home: Path, variable: str, fallback: str) -> Path:
    value = env.get(variable)
    base = _path_from_env(value) if value else home / "AppData" / fallback
    return base / APP_NAME


def _user_config_path(platform: str, env: Mapping[str, str], home: Path) -> Path:
    if platform == "win32":
        return _appdata_base(env, home, "APPDATA", "Roaming") / "config.toml"
    return home / ".config" / "freefall" / "config.toml"


def user_config_path(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path:
    """Return the primary per-user config file for the current platform."""
    env = _env(env)
    platform = _platform(platform)
    return _user_config_path(platform, env, _user_home(platform, env, home))


def legacy_config_path(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path:
    """Return the historical dot-directory config file."""
    env = _env(env)
    platform = _platform(platform)
    return _user_home(platform, env, home) / ".config" / "freefall" / "config.toml"


def config_paths(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> list[Path]:
    """Return user config files in load order (later files win)."""
    env = _env(env)
    platform = _platform(platform)
    user_home = _user_home(platform, env, home)
    current = _user_config_path(platform, env, user_home)
    if platform != "win32":
        return [current]
    legacy = user_home / ".config" / "freefall" / "config.toml"
    return [legacy, current]


def _has_entries(path: Path) -> bool:
    try:
        return path.is_dir() and next(path.iterdir(), None) is not None
    except OSError:
        return False


def legacy_data_dir(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path:
    """Return the historical data directory without creating or moving it."""
    env = _env(env)
    platform = _platform(platform)
    return _user_home(platform, env, home) / ".freefall"


def resolve_data_dir(
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: str | Path | None = None,
) -> Path:
    """Resolve the data directory shared by config, control endpoints and tasks.

    FREEFALL_DATA_DIR always wins. On Windows, the native LOCALAPPDATA location
    is used unless it has no data while the legacy ~/.freefall directory does.
    Existing legacy data is reused in place; nothing is copied or deleted.
    """
    env = _env(env)
    platform = _platform(platform)
    override = env.get("FREEFALL_DATA_DIR")
    if override:
        return _path_from_env(override)

    user_home = _user_home(platform, env, home)
    if platform == "win32":
        local = env.get("LOCALAPPDATA")
        base = _path_from_env(local) if local else user_home / "AppData" / "Local"
        native = base / APP_NAME
        legacy = user_home / ".freefall"
        if _has_entries(native):
            return native
        if _has_entries(legacy):
            return legacy
        return native
    return user_home / ".freefall"
