"""Offline Windows integration tests for opt-in encrypted chat profiles."""

import sys
from io import StringIO

import pytest

from freefall import cli
from freefall.chat_profile import Profile
from freefall.chat_store import Changed, Damaged
from freefall.config import Config
from freefall.providers.fake import FakeProvider

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="uses Windows DPAPI")


def test_cli_resume_isolated_profile_and_purge(monkeypatch, tmp_path):
    model = FakeProvider(script=["first", "second", "third", "fourth", "fifth", "sixth"])
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: model)
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)

    def chat(commands, name):
        monkeypatch.setattr("sys.stdin", StringIO(commands + "\n"))
        return cli.main(["chat", "--provider", "fake:offline", "--memory", name])

    assert chat("/remember project=CEDAR\nCEDAR planning\n/once outside", "work") == 0
    assert [m.content for m in model.calls[1]["messages"]] == ["outside"]
    assert chat("unrelated", "other") == 0
    assert [m.content for m in model.calls[2]["messages"]] == ["unrelated"]
    assert chat("follow up\n/purge cedar", "work") == 0
    assert [m.content for m in model.calls[3]["messages"]][:2] == ["CEDAR planning", "first"]
    assert "CEDAR" in model.calls[3]["messages"][-1].content
    assert chat("continue", "work") == 0
    assert [m.content for m in model.calls[4]["messages"]] == ["follow up", "fourth", "continue"]
    files = list((tmp_path / "chat").glob("*.dpapi"))
    assert len(files) == 2
    assert all(b"follow up" not in path.read_bytes() for path in files)


def test_concurrent_delete_and_corruption_fail_closed(tmp_path):
    cfg = Config(provider="fake:demo", data_dir=str(tmp_path))
    first = Profile(cfg, "test")
    topics = first.load()
    topics.current.append("secret", "answer")
    first.save(topics)
    second = Profile(cfg, "test")
    stale = second.load()
    topics.current.clear()
    first.save(topics)
    with pytest.raises(Changed):
        second.store.check()
    with pytest.raises(Changed):
        second.save(stale)
    assert not second.load().current.turns
    first.store.path.write_bytes(b"unreadable")
    with pytest.raises(Damaged):
        first.load()
    with pytest.raises(Damaged):
        first.save(topics)
    assert first.store.path.read_bytes() == b"unreadable"


def test_failed_reload_does_not_authorize_a_stale_request_or_write(tmp_path):
    cfg = Config(provider="fake:demo", data_dir=str(tmp_path))
    profile = Profile(cfg, "work")
    previous = profile.load()
    previous.current.pins.put("project", "old")
    profile.save(previous)

    writer = Profile(cfg, "work")
    writer.load()
    writer.store.save({"version": 99, "topics": []})
    original = writer.store.path.read_bytes()
    with pytest.raises(Damaged):
        profile.load()
    with pytest.raises(Changed):
        profile.store.check()
    with pytest.raises(Damaged):
        profile.save(previous)
    assert writer.store.path.read_bytes() == original


def test_replace_failure_preserves_previous_profile_and_removes_temp(tmp_path, monkeypatch):
    import win32file

    profile = Profile(Config(provider="fake:demo", data_dir=str(tmp_path)), "work")
    topics = profile.load()
    topics.current.append("before", "complete")
    profile.save(topics)
    original = profile.store.path.read_bytes()

    def fail(*args):
        raise OSError("simulated failed replacement")

    monkeypatch.setattr(win32file, "MoveFileEx", fail)
    topics.current.append("after", "failed")
    with pytest.raises(OSError):
        profile.save(topics)
    assert profile.store.path.read_bytes() == original
    assert not list(profile.store.path.parent.glob("*.tmp"))
    assert profile.load().current.turns == (("before", "complete"),)


def test_reload_does_not_reuse_a_closed_topic_number(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", StringIO("/new Red\n/close\n/reload\n/new Blue\n/switch 1\n/switch 2\n/topics\n"))
    assert cli.main(["chat", "--provider", "fake:offline", "--memory", "topics"]) == 0
    output = capsys.readouterr()
    assert "Topic 3: Blue" in output.out
    assert "Unknown topic" in output.err
    assert "* 1  Untitled" in output.out


def test_reopen_keeps_notes_and_app_preferences_but_drops_app_turns(tmp_path):
    profile = Profile(Config(provider="fake:demo", data_dir=str(tmp_path)), "work")
    topics = profile.load()
    topic = topics.current
    topic.recall.enabled = True
    topic.append("Our codename is Cedar.", "response")
    for _ in range(8):
        topic.append("filler", "response")
    topic.select_app("Writer.exe")
    topic.selected.pins.put("layout", "two columns")
    topic.selected.append("window-only", "private reply")
    profile.save(topics)
    restored = profile.load().current
    assert restored.selected is restored
    assert restored.recall.select("codename") == [(1, "Our codename is Cedar.")]
    restored.select_app("writer")
    assert restored.selected.pins.items == {"layout": "two columns"}
    assert not restored.selected.turns
    assert b"Cedar" not in profile.store.path.read_bytes()


def test_guide_reads_only_matching_app_preferences_and_rechecks_deletion(tmp_path):
    import asyncio

    from freefall.chat_profile import GuidePreferences
    from freefall.server.session import Session

    cfg = Config(provider="fake:demo", decider="fake", data_dir=str(tmp_path))
    profile = Profile(cfg, "work")
    topics = profile.load()
    topics.current.pins.put("project", "private-topic")
    topics.current.select_app("Mail")
    topics.current.selected.pins.put("style", "short subject")
    profile.save(topics)
    session = Session(cfg, ws=object())
    session.guide_preferences = GuidePreferences(cfg, "work", "1", "mail.exe")

    async def hints(app="Mail", mode="guide", capture="app", provider="fake:demo", user=True):
        session.target_app, session.mode, session.capture_mode = app, mode, capture
        brain = session.brain(planning=True)
        await session._add_guide_preferences(brain, provider, user)
        assert "private-topic" not in str(brain.hints)
        assert all(note in brain.private_hints for note in brain.hints if "short subject" in note)
        return str(brain.hints)

    async def exercise():
        assert "short subject" in await hints()
        for args in [
            dict(app="Mailspring"),
            dict(mode="dry-run"),
            dict(mode="background"),
            dict(capture="screen"),
            dict(provider="fake:other"),
            dict(user=False),
        ]:
            assert "short subject" not in await hints(**args)
        session.app_notes = False
        assert "short subject" not in await hints()
        session.app_notes = True
        topics.current.selected.pins.remove("style")
        profile.save(topics)
        assert "short subject" not in await hints()

    try:
        asyncio.run(exercise())
    finally:
        session.tasks.close()


def test_old_profile_remains_readable_and_upgrades_on_save(tmp_path):
    profile = Profile(Config(provider="fake:demo", data_dir=str(tmp_path)), "work")
    profile.load()
    row = {"id": 2, "title": "old", "limit": 1, "turns": [["question", "answer"]], "pins": {"a": "b"}}
    profile.store.save({"version": 1, "topics": [row], "active": 2, "next_id": 8})
    original = profile.store.path.read_bytes()
    topics = profile.load()
    assert profile.store.path.read_bytes() == original
    assert not topics.current.recall.enabled and not topics.current.apps
    topics.current.recall.enabled = True
    profile.save(topics)
    loaded = profile.load()
    assert loaded.current.recall.enabled and loaded.next_id == 8
    assert loaded.current.turns == (("question", "answer"),) and loaded.current.pins.items == {"a": "b"}


@pytest.mark.parametrize("before_resume", [0, 8])
def test_profile_reload_does_not_resurrect_corrected_notes(tmp_path, before_resume):
    profile = Profile(Config(provider="fake:demo", data_dir=str(tmp_path)), "paused")
    topics = profile.load()
    topic = topics.current
    topic.recall.enabled = True
    topic.append("Our meeting is Monday.", "ok")
    for _ in range(8):
        topic.append("filler", "ok")
    assert topic.recall.notes == ["Our meeting is Monday."]
    topic.recall.enabled = False
    topic.append("Our meeting is Friday.", "ok")
    for _ in range(before_resume):
        topic.append("filler", "ok")
    profile.save(topics)
    reopened = profile.load().current
    reopened.recall.enabled = True
    assert not reopened.recall.select("When is our meeting?")
    for _ in range(8):
        reopened.append("filler", "ok")
    assert not reopened.recall.notes


def test_v2_profile_cannot_relearn_paused_prompts_or_revive_contradicted_notes(tmp_path):
    profile = Profile(Config(provider="fake:demo", data_dir=str(tmp_path)), "migrated")
    profile.load()
    row = {
        "id": 1,
        "title": "",
        "limit": 8,
        "pins": {},
        "turns": [["Our meeting is Friday.", "ok"]],
        "recall": {"enabled": True, "notes": ["Our meeting is Monday.", "Our database is SQLite."]},
    }
    profile.store.save({"version": 2, "topics": [row], "active": 1})
    topic = profile.load().current
    assert topic.recall.notes == ["Our database is SQLite."]
    for _ in range(8):
        topic.append("next", "ok")
    assert topic.recall.notes == ["Our database is SQLite."]


@pytest.mark.parametrize("bad", [[1], [True, False], "true"])
def test_profile_rejects_inconsistent_recall_flags(tmp_path, bad):
    profile = Profile(Config(provider="fake:demo", data_dir=str(tmp_path)), "work")
    topics = profile.load()
    topics.current.append("one", "response")
    profile.save(topics)
    data = profile.store.load()
    data["topics"][0]["recall_allowed"] = bad
    profile.store.save(data)
    with pytest.raises(Damaged):
        profile.load()


def test_unpin_does_not_revive_an_old_value_after_profile_reload(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    provider = FakeProvider(script=["ok"] * 20)
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: provider)

    def chat(lines):
        monkeypatch.setattr("sys.stdin", StringIO("\n".join(lines) + "\n"))
        assert cli.main(["chat", "--memory", "test", "--provider", "fake:demo"]) == 0

    chat(["/recall on", "Our meeting is Monday. Our database is Redis.", "/remember meeting=Friday"])
    chat(["/unpin meeting"])
    chat([*(["next"] * 8), "When is our meeting?", "Which database do we use?"])
    assert provider.calls[-2]["messages"][-1].content == "When is our meeting?"
    assert "Redis" in provider.calls[-1]["messages"][-1].content


@pytest.mark.parametrize("bad", [[True], [True, 1], [False, True, True], [False, "true"]])
def test_profile_rejects_bad_sentence_flags(tmp_path, bad):
    profile = Profile(Config(provider="fake:demo", data_dir=str(tmp_path)), "partial")
    topics = profile.load()
    topics.current.append("Our meeting is Monday. Our database is Redis.", "ok")
    profile.save(topics)
    data = profile.store.load()
    data["topics"][0]["recall_allowed"] = [bad]
    profile.store.save(data)
    with pytest.raises(Damaged):
        profile.load()


def test_unpin_after_loading_v3_preserves_other_sentences_across_two_removals(tmp_path):
    profile = Profile(Config(provider="fake:demo", data_dir=str(tmp_path)), "upgrade")
    profile.load()
    prompt = "Our meeting is Monday. Our database is Redis. Our budget is 430."
    row = {
        "id": 1,
        "title": "",
        "limit": 8,
        "turns": [[prompt, "ok"]],
        "pins": {"budget": "700", "meeting": "Friday"},
        "recall": {"enabled": True, "notes": []},
        "recall_allowed": [True],
    }
    profile.store.save({"version": 3, "topics": [row], "active": 1})
    topics = profile.load()
    topics.current.unpin("meeting")
    profile.save(topics)
    topics = profile.load()
    topics.current.unpin("budget")
    profile.save(topics)
    restored = profile.load().current
    assert restored.turns == ((prompt, "ok"),)
    for _ in range(8):
        restored.append("next", "ok")
    assert restored.recall.notes == ["Our database is Redis."]
