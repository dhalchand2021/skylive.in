import asyncio
import json
import sys
from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image, ImageDraw

from freefall.commands import parse_line
from freefall.config import Config
from freefall.instant import InstantError
from freefall.server import desktop_folder as folder
from freefall.server.dispatch import WireSink, same_click_target
from freefall.server.session import Session
from freefall.types import Frame


def desktop():
    return Frame(b"", 2560, 781, 0, meta={"display": 1, "meta_received": True})


def drive():
    s = Session(Config(provider="ollama:fixture", decider="fake"))
    s.mode, s.modes = "drive", {"drive"}
    s.local, s.owner, s.consent = False, True, True
    s.capabilities = {"desktop.folder", "click.recheck", "replies.k2"}
    return s


@pytest.mark.parametrize(
    "text",
    [
        "Create a new folder on the desktop.",
        "Can you create a new folder on the desktop?",
        "Please make a folder on my Desktop",
    ],
)
@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory descriptors")
def test_exact_request_and_unique_names(tmp_path, text):
    name = folder.match(text)
    assert name is True
    assert folder.create(name, tmp_path) == "untitled folder"
    assert folder.create(name, tmp_path) == "untitled folder 2"


@pytest.mark.parametrize(
    "text",
    [
        "Don't make a folder on my Desktop",
        "How do I create a folder on my desktop?",
        "Create a folder on my Desktop and delete a file",
        "Create a folder in Downloads",
    ],
)
def test_no_implicit_folder(text):
    assert folder.match(text) is None


@pytest.mark.parametrize("name", ["../escape", "/tmp/test", ".hidden", "a:b", "..", "a/b", "one\ntwo", ""])
def test_reject_path(tmp_path, name):
    with pytest.raises(InstantError):
        folder.create(name, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory descriptors")
def test_collision_and_symlink(tmp_path):
    assert folder.match('Create a folder named "Test 1" on the Desktop.') == "Test 1"
    assert folder.match("Create a new folder on my Desktop called Test 1.") == "Test 1"
    (tmp_path / "Test 1").write_text("unchanged")
    with pytest.raises(InstantError):
        folder.create("Test 1", tmp_path)
    assert (tmp_path / "Test 1").read_text() == "unchanged"
    (tmp_path / "link").symlink_to(tmp_path)
    with pytest.raises(InstantError):
        folder.create("Other", tmp_path / "link")
    assert not (tmp_path / "Other").exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS Desktop integration")
def test_direct_request_end_to_end(monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    desk = tmp_path / "Desktop"
    desk.mkdir()

    async def run():
        s = drive()
        events = []

        async def emit(kind, **data):
            events.append((kind, data))

        s.emit = emit
        for _ in range(2):
            await s.receive(
                json.dumps(
                    dict(type="input.text.append", data=dict(text="Create a folder on my desktop called Photos."))
                )
            )
            await s.job
        assert (desk / "Photos").is_dir()
        assert len([e for e, d in events if e == "say" and "Photos" in d["text"]]) == 1
        assert any(e == "error" and "already" in d["message"] for e, d in events)
        assert not any(e == "computer.commands" for e, d in events)

    asyncio.run(run())


@pytest.mark.parametrize(
    "attr,value",
    [
        ("owner", False),
        ("mode", "guide"),
        ("mode", "dry-run"),
        ("capture_mode", "app"),
        ("consent", False),
        ("local", True),
        ("live", True),
        ("capabilities", set()),
    ],
)
def test_scope(attr, value):
    s = drive()
    setattr(s, attr, value)
    assert not s.can_make_desktop_folder()


def picture(change=None):
    image = Image.new("RGB", (2560, 781), "white")
    if change:
        ImageDraw.Draw(image).rectangle(change, fill="black")
    out = BytesIO()
    image.save(out, "JPEG")
    return out.getvalue()


def test_changed_geometry_and_bad_frame():
    a = replace(desktop(), jpeg=picture(), seq=1)
    b = replace(a, seq=2, t=2)
    cmd = parse_line("click 2400 600 right", width=2560, height=781)
    assert same_click_target(cmd, a, b)
    assert not same_click_target(cmd, a, replace(b, meta={"display": 0}))
    assert not same_click_target(cmd, a, replace(b, jpeg=b"bad"))
    assert not same_click_target(cmd, a, replace(b, width=200))
    assert not same_click_target(cmd, a, replace(b, meta={"display": 1, "region": [40, 50, 2560, 781]}))


@pytest.mark.parametrize("event", ["remote", "same", "changed", "stop", "hold", "timeout"])
def test_recheck_never_posts_unverified_click(event):
    async def run():
        s = drive()
        s.cmd_id = "test"
        a = s.ring.push(replace(desktop(), jpeg=picture(), t=s.clock.now() - 9))
        sent = []

        async def request(key, kind, timeout, **kw):
            sent.extend(kw["cmds"])
            return {"ok": True}

        s.request = request

        async def updated(predicate, timeout):
            if event == "timeout":
                return None
            if event == "stop":
                s.stopping = True
            if event == "hold":
                s.note_frames_held("secure field")
            rect = {"remote": (120, 190, 220, 280), "changed": (2398, 598, 2402, 602)}.get(event)
            b = s.ring.push(replace(a, jpeg=picture(rect), t=s.clock.now()))
            assert predicate(b)
            return b

        s.ring.wait_for = updated
        cmd = parse_line("click 2400 600 right", width=2560, height=781)
        result = await WireSink(s).execute(cmd, a)
        if event in ("same", "remote"):
            assert not result.error and len(sent) == 1
            assert sent[0]["frame_seq"] == 2 and sent[0]["rechecked"]
            assert sent[0]["line"] == "click 2400 600 right"
        else:
            assert result.error and not sent

    asyncio.run(run())


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory descriptors")
def test_permission_denied_is_not_success(tmp_path, monkeypatch):
    def denied(*args, **kwargs):
        raise PermissionError()

    monkeypatch.setattr(folder.os, "mkdir", denied)
    with pytest.raises(InstantError, match="access was denied"):
        folder.create("Photos", tmp_path)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX directory descriptors")
def test_verification_failure_never_retries(tmp_path, monkeypatch):
    from types import SimpleNamespace

    real = folder.os.stat

    def missing(path, *args, **kwargs):
        if kwargs.get("dir_fd") is not None:
            return SimpleNamespace(st_mode=0)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(folder.os, "stat", missing)
    with pytest.raises(InstantError, match="could not verify"):
        folder.create(True, tmp_path)
    assert len(list(tmp_path.iterdir())) == 1


def test_replays_and_model_tasks_cannot_use_folder_shortcut(monkeypatch):
    async def run():
        s = drive()

        def no_planning(*args, **kwargs):
            raise RuntimeError("regular planner")

        monkeypatch.setattr(s, "require_key", no_planning)
        with pytest.raises(RuntimeError, match="regular planner"):
            await s.start("Create a folder on my Desktop.", user=False)
        with pytest.raises(RuntimeError, match="regular planner"):
            await s.start("Create a folder on my Desktop.", user=True, key=123)
        assert s.job is None

    asyncio.run(run())
