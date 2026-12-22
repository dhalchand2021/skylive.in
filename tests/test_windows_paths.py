"""Windows-native config/data paths and compatibility with legacy dot paths."""
from __future__ import annotations

import sys
from pathlib import Path

from freefall import config, paths, server
from freefall.tasks import TaskStore


def windows_env(tmp_path):
    home = tmp_path / "home"
    roaming = tmp_path / "roaming"
    local = tmp_path / "local"
    home.mkdir()
    return home, roaming, local, {
        "USERPROFILE": str(home),
        "HOME": str(home),
        "APPDATA": str(roaming),
        "LOCALAPPDATA": str(local),
    }


def apply_env(monkeypatch, env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def test_windows_native_config_and_data_paths(tmp_path):
    home, roaming, local, env = windows_env(tmp_path)

    assert paths.user_config_path("win32", env, home) == roaming / "Freefall" / "config.toml"
    assert paths.config_paths("win32", env, home) == [
        home / ".config" / "freefall" / "config.toml",
        roaming / "Freefall" / "config.toml",
    ]
    assert paths.resolve_data_dir("win32", env, home) == local / "Freefall"


def test_windows_env_fallbacks_use_user_profile(tmp_path):
    home = tmp_path / "profile"

    for home_var in ("USERPROFILE", "HOME"):
        env = {home_var: str(home), "APPDATA": "", "LOCALAPPDATA": ""}
        assert paths.user_config_path("win32", env) == home / "AppData" / "Roaming" / "Freefall" / "config.toml"
        assert paths.resolve_data_dir("win32", env) == home / "AppData" / "Local" / "Freefall"


def test_module_config_paths_use_platform_helpers():
    assert config.CONFIG_PATHS == [*paths.config_paths(), config.CWD_CONFIG]


def test_windows_legacy_config_loads_and_current_config_wins(monkeypatch, tmp_path):
    home, _roaming, _local, env = windows_env(tmp_path)
    legacy = paths.legacy_config_path("win32", env, home)
    current = paths.user_config_path("win32", env, home)
    legacy.parent.mkdir(parents=True)
    legacy.write_text('provider = "legacy"\nmax_turns = 3\n', encoding="utf-8")

    monkeypatch.setattr(
        config,
        "CONFIG_PATHS",
        [*paths.config_paths("win32", env, home), config.CWD_CONFIG],
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FREEFALL_PROVIDER", raising=False)
    monkeypatch.delenv("FREEFALL_MAX_TURNS", raising=False)

    cfg = config.load_config()
    assert cfg.provider == "legacy"
    assert cfg.max_turns == 3

    current.parent.mkdir(parents=True)
    current.write_text('provider = "current"\n', encoding="utf-8")
    cfg = config.load_config()
    assert cfg.provider == "current"
    assert cfg.max_turns == 3


def test_config_paths_can_still_be_patched(monkeypatch, tmp_path):
    custom = tmp_path / "custom.toml"
    custom.write_text('provider = "patched"\n', encoding="utf-8")
    (tmp_path / "freefall.toml").write_text('provider = "cwd"\n', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATHS", [custom])
    monkeypatch.delenv("FREEFALL_PROVIDER", raising=False)

    assert config.load_config().provider == "patched"


def test_windows_legacy_data_is_reused_without_copying_or_deleting(tmp_path):
    home, _roaming, local, env = windows_env(tmp_path)
    native = local / "Freefall"
    legacy = paths.legacy_data_dir("win32", env, home)
    legacy.mkdir()
    legacy_db = legacy / "tasks.sqlite"
    legacy_db.write_bytes(b"legacy-data")

    assert paths.resolve_data_dir("win32", env, home) == legacy
    assert legacy_db.read_bytes() == b"legacy-data"
    assert not native.exists()


def test_windows_control_endpoint_uses_legacy_data_when_present(monkeypatch, tmp_path):
    home, _roaming, local, env = windows_env(tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    apply_env(monkeypatch, env)
    monkeypatch.delenv("FREEFALL_DATA_DIR", raising=False)

    legacy = paths.legacy_data_dir("win32", env, home)
    legacy.mkdir()
    (legacy / "tasks.sqlite").write_bytes(b"legacy-data")

    assert server.socket_path(8765) == legacy / "control-8765.json"
    assert not (local / "Freefall").exists()


def test_windows_legacy_data_wins_when_native_dir_is_empty(tmp_path):
    home, _roaming, local, env = windows_env(tmp_path)
    native = local / "Freefall"
    native.mkdir(parents=True)
    legacy = paths.legacy_data_dir("win32", env, home)
    legacy.mkdir()
    (legacy / "tasks.sqlite").write_bytes(b"legacy-data")

    assert paths.resolve_data_dir("win32", env, home) == legacy
    assert not (native / "tasks.sqlite").exists()


def test_windows_native_data_wins_when_both_locations_have_data(tmp_path):
    home, _roaming, local, env = windows_env(tmp_path)
    native = local / "Freefall"
    native.mkdir(parents=True)
    (native / "tasks.sqlite").write_bytes(b"native-data")
    legacy = paths.legacy_data_dir("win32", env, home)
    legacy.mkdir()
    (legacy / "tasks.sqlite").write_bytes(b"legacy-data")

    assert paths.resolve_data_dir("win32", env, home) == native
    assert (native / "tasks.sqlite").read_bytes() == b"native-data"
    assert (legacy / "tasks.sqlite").read_bytes() == b"legacy-data"


def test_config_default_data_dir_uses_resolved_windows_location(monkeypatch, tmp_path):
    home, _roaming, local, env = windows_env(tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    apply_env(monkeypatch, env)
    monkeypatch.delenv("FREEFALL_DATA_DIR", raising=False)

    assert Path(config.Config().data_dir) == local / "Freefall"

    legacy = home / ".freefall"
    legacy.mkdir()
    (legacy / "tasks.sqlite").write_bytes(b"legacy-data")
    assert Path(config.Config().data_dir) == legacy


def test_freefall_data_dir_override_aligns_config_control_endpoint_and_task_store(
    monkeypatch, tmp_path
):
    home, _roaming, local, env = windows_env(tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    apply_env(monkeypatch, env)
    monkeypatch.setattr(config, "CONFIG_PATHS", [])

    legacy = home / ".freefall"
    legacy.mkdir()
    (legacy / "tasks.sqlite").write_bytes(b"legacy-data")
    override = tmp_path / "custom-data"
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(override))

    cfg = config.load_config()
    assert Path(cfg.data_dir) == override
    assert Path(config.Config().data_dir) == override

    endpoint = server.socket_path(8765)
    assert endpoint == override / "control-8765.json"

    TaskStore(Path(cfg.data_dir) / "tasks.sqlite").close()
    assert endpoint.parent == (Path(cfg.data_dir) / "tasks.sqlite").parent
    assert (override / "tasks.sqlite").is_file()
    assert not (local / "Freefall").exists()
    assert (legacy / "tasks.sqlite").read_bytes() == b"legacy-data"


def test_posix_default_config_and_data_paths_are_unchanged(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "HOME": str(home),
        "APPDATA": str(tmp_path / "roaming"),
        "LOCALAPPDATA": str(tmp_path / "local"),
    }

    for platform in ("darwin", "linux"):
        assert paths.user_config_path(platform, env, home) == home / ".config" / "freefall" / "config.toml"
        assert paths.config_paths(platform, env, home) == [home / ".config" / "freefall" / "config.toml"]
        assert paths.resolve_data_dir(platform, env, home) == home / ".freefall"


def test_freefall_data_dir_override_works_on_posix(tmp_path):
    home = tmp_path / "home"
    custom = tmp_path / "custom"
    env = {"HOME": str(home), "FREEFALL_DATA_DIR": str(custom)}

    assert paths.resolve_data_dir("linux", env, home) == custom
