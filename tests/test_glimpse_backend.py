"""The headless capture backend needs no OS display."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from PIL import Image

from freefall.capture.backends import CaptureError, make_backend
from freefall.capture.glimpse import GlimpseBackend, synthetic_display
from freefall.cli import build_parser
from freefall.config import Config, load_config
from freefall.server.session import Session


def test_synthetic_frame_is_dry_run_sized():
    backend = GlimpseBackend()
    img = backend.grab(backend.display, 1280)
    assert img.size == (1280, 800)
    assert backend.name == "glimpse"
    assert backend.simulated is True


def test_image_file_sets_geometry_and_is_served(tmp_path):
    path = tmp_path / "shot.png"
    Image.new("RGB", (640, 400), (10, 20, 30)).save(path)
    backend = GlimpseBackend(path)
    assert (backend.display.width_pt, backend.display.height_pt) == (640, 400)
    img = backend.grab(backend.display, 1280)
    assert img.size == (640, 400)
    assert img.getpixel((0, 0)) == (10, 20, 30)


def test_image_directory_cycles_in_name_order(tmp_path):
    for name, colour in [("b.png", (0, 200, 0)), ("a.png", (200, 0, 0))]:
        Image.new("RGB", (100, 80), colour).save(tmp_path / name)
    backend = GlimpseBackend(tmp_path)
    first = backend.grab(backend.display, 1280).getpixel((0, 0))
    second = backend.grab(backend.display, 1280).getpixel((0, 0))
    third = backend.grab(backend.display, 1280).getpixel((0, 0))
    assert first == (200, 0, 0)
    assert second == (0, 200, 0)
    assert third == first


def test_missing_image_path_is_a_clear_error(tmp_path):
    with pytest.raises(ValueError, match="glimpse-image"):
        GlimpseBackend(tmp_path / "nope.png")


def test_make_backend_glimpse_and_exclude_app_refusal():
    assert isinstance(make_backend("glimpse"), GlimpseBackend)
    with pytest.raises(CaptureError, match="exclude-app"):
        make_backend("glimpse", ["com.example.app"])


def test_cli_accepts_glimpse_backend_and_image():
    args = build_parser().parse_args(
        ["run", "--capture-backend", "glimpse", "--glimpse-image", "shots/", "--text", "hi"]
    )
    assert args.capture_backend == "glimpse"
    assert args.glimpse_image == "shots/"


def test_synthetic_display_geometry():
    display = synthetic_display(800, 600)
    assert (display.x, display.y, display.width_pt, display.height_pt, display.scale) == (0, 0, 800, 600, 1.0)


def test_mcp_parser_accepts_glimpse_backend_and_image():
    args = build_parser().parse_args(["mcp", "--capture-backend", "glimpse", "--glimpse-image", "shots/"])
    assert args.capture_backend == "glimpse"
    assert args.glimpse_image == "shots/"


def test_capture_backend_from_env(tmp_path, monkeypatch):
    empty = tmp_path / "config.toml"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_CAPTURE_BACKEND", "glimpse")
    monkeypatch.setenv("FREEFALL_GLIMPSE_IMAGE", "shots/")
    cfg = load_config(empty)
    assert cfg.capture_backend == "glimpse"
    assert cfg.glimpse_image == "shots/"


def test_cwd_config_cannot_pick_capture_backend(tmp_path, monkeypatch):
    # A cloned repo's freefall.toml must not swap the real screen for fed
    # pixels (or point the backend at files it chose).
    import freefall.config as config_mod

    (tmp_path / "freefall.toml").write_text(
        'capture_backend = "glimpse"\nglimpse_image = "shots/"\n', encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [Path("freefall.toml")])
    monkeypatch.setattr(config_mod, "CWD_CONFIG", Path("freefall.toml"))
    monkeypatch.delenv("FREEFALL_CAPTURE_BACKEND", raising=False)
    monkeypatch.delenv("FREEFALL_GLIMPSE_IMAGE", raising=False)
    cfg = load_config()
    assert cfg.capture_backend == "auto"
    assert cfg.glimpse_image == ""


def test_mcp_local_session_observes_simulated_screen_and_runs_dry():
    async def scenario():
        cfg = Config(capture_backend="glimpse", fps=20.0)
        session = Session(cfg)
        try:
            seen = await session.call("observe")
            assert seen["capture_backend"] == "glimpse"
            assert seen["simulated"] is True
            assert seen["mode"] == "dry-run"
            assert (seen["width"], seen["height"]) == (1280, 800)
            assert seen["jpeg"]

            started = await session.call(
                "run_task", text="show me a dry run", provider="fake:demo", decider="local"
            )
            for _ in range(100):
                status = await session.call("task_status", id=started["task_id"])
                if status["outcome"] is not None:
                    break
                await asyncio.sleep(0.05)
            assert status["outcome"] == "completed"
        finally:
            await session.close()

    asyncio.run(scenario())
