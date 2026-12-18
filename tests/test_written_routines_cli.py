"""freefall routines: manage written routines and run one. No screen or model."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from freefall import cli, providers
from freefall.capture import backends, displays
from freefall.providers.fake import FakeProvider
from freefall.tasks.written import Written, WrittenStore
from freefall.types import DisplayGeometry


@pytest.fixture
def store(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(f'data_dir = "{(tmp_path / "data").as_posix()}"\n', encoding="utf-8")
    store = WrittenStore.in_data_dir(tmp_path / "data")
    store.config = str(config)
    return store


@pytest.fixture
def ran(monkeypatch):
    start = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_run_async", start)
    return start


def routines(store, *args):
    return cli.main(["routines", args[0], "--config", store.config, *args[1:]])


def answer(monkeypatch, text):
    def ask(prompt):
        if text is None:
            raise EOFError
        return text

    monkeypatch.setattr("freefall.safety.terminal.ask_line", ask)


def test_add_list_show_remove(store, capsys):
    assert routines(store, "list") == 0
    assert "no routines yet" in capsys.readouterr().out
    assert routines(store, "add", "Check my draft", "--text", "List {what}.", "--app", "TextEdit") == 0
    assert routines(store, "add", "tidy up", "--text", "Press Search.", "--act") == 0
    assert store.get("check my draft") == Written("Check my draft", "List {what}.", app="TextEdit")
    assert store.get("tidy up").mode == "act"
    capsys.readouterr()
    assert routines(store, "list") == 0
    out = capsys.readouterr().out
    assert "Check my draft" in out and "review only" in out and "TextEdit" in out and "what" in out
    assert "tidy up" in out and "can act" in out
    assert routines(store, "show", "CHECK my draft") == 0
    assert capsys.readouterr().out == store.get("check my draft").dump()
    assert routines(store, "remove", "tidy up") == 0 and store.get("tidy up") is None
    assert routines(store, "remove", "tidy up") == 2 and routines(store, "show", "tidy up") == 2


def test_add_from_a_file_and_replace(store, tmp_path, capsys):
    text = tmp_path / "steps.txt"
    text.write_text("First.\nSecond.\n", encoding="utf-8")
    assert routines(store, "add", "steps", "--file", str(text)) == 0
    assert store.get("steps").instructions == "First.\nSecond."
    assert routines(store, "add", "Steps", "--text", "New.") == 2
    assert "already exists" in capsys.readouterr().err
    assert routines(store, "add", "Steps", "--text", "New.", "--replace") == 0
    assert store.get("steps").instructions == "New."
    assert routines(store, "add", "x", "--file", str(tmp_path / "missing.txt")) == 2


def test_list_warns_about_a_broken_file(store, capsys):
    routines(store, "add", "ok", "--text", "x")
    (store.folder / "broken.md").write_text("hello", encoding="utf-8")
    assert routines(store, "list") == 0
    captured = capsys.readouterr()
    assert "broken.md" in captured.err and "ok" in captured.out


@pytest.mark.parametrize("reply, saved", [("yes", True), ("no", False), ("", False), (None, False)])
def test_import_shows_text_and_asks(store, tmp_path, monkeypatch, capsys, reply, saved):
    shared = tmp_path / "shared.md"
    shared.write_text(Written("tidy up", "Press Search.", mode="act").dump(), encoding="utf-8")
    answer(monkeypatch, reply)
    assert routines(store, "import", str(shared)) == (0 if saved else 2)
    out = capsys.readouterr().out
    assert "Press Search." in out and "can act" in out
    assert (store.get("tidy up") is not None) == saved


def test_import_yes_and_bad_file(store, tmp_path, capsys):
    shared = tmp_path / "shared.md"
    shared.write_text(Written("a", "Read.").dump(), encoding="utf-8")
    assert routines(store, "import", str(shared), "--yes") == 0 and store.get("a")
    assert routines(store, "import", str(shared), "--yes") == 2  # never replaces without --replace
    shared.write_text("hello", encoding="utf-8")
    assert routines(store, "import", str(shared), "--yes") == 2
    assert "shared.md" in capsys.readouterr().err


def test_export_never_overwrites(store, tmp_path):
    routines(store, "add", "a", "--text", "Read.")
    out = tmp_path / "a.md"
    assert routines(store, "export", "a", str(out)) == 0
    assert Written.parse(out.read_text(encoding="utf-8")) == store.get("a")
    out.write_text("mine", encoding="utf-8")
    assert routines(store, "export", "a", str(out)) == 2
    assert out.read_text(encoding="utf-8") == "mine"
    other = tmp_path / "other.md"
    assert routines(store, "export", "no such name", str(other)) == 2 and not other.exists()


def test_run_review_uses_guide(store, ran):
    routines(store, "add", "check", "--text", "List {what} for {who}.")
    flags = ["--provider", "fake:demo", "--quiet"]
    assert routines(store, "run", "check", "--set", "what=dates", "--set", "Who=Ana = Co", *flags) == 0
    args, cfg = ran.await_args.args
    assert args.text == "List dates for Ana = Co." and args.guide is True and not args.live and args.quiet
    assert cfg.provider == "fake:demo"


def test_review_refuses_live(store, ran, capsys):
    routines(store, "add", "check", "--text", "Read.")
    assert routines(store, "run", "check", "--live", "--yes-live", "--provider", "ollama:test") == 2
    assert "review" in capsys.readouterr().err
    ran.assert_not_awaited()


def test_act_is_dry_run_by_default(store, ran):
    routines(store, "add", "tidy", "--text", "Press Search.", "--act")
    assert routines(store, "run", "tidy", "--provider", "ollama:test") == 0
    args, cfg = ran.await_args.args
    assert args.guide is False and not args.live
    assert routines(store, "run", "tidy", "--provider", "ollama:test", "--live", "--yes-live") == 0
    assert ran.await_args.args[0].live is True


@pytest.mark.parametrize("extra", [[], ["--set", "other=1"], ["--set", "who"], ["--set", "who=a", "--set", "who=b"]])
def test_missing_or_bad_blank_exits_2(store, ran, capsys, extra):
    routines(store, "add", "check", "--text", "List {who}.")
    assert routines(store, "run", "check", "--provider", "fake:demo", *extra) == 2
    assert capsys.readouterr().err
    assert routines(store, "run", "nothing", "--provider", "fake:demo") == 2
    ran.assert_not_awaited()


def test_an_ordinary_run_is_not_guide(ran):
    assert cli.main(["run", "--provider", "fake:demo", "--text", "hi"]) == 0
    assert not getattr(ran.await_args.args[0], "guide", False)


def test_review_run_refuses_clicks_and_prints_the_whole_answer(store, tmp_path, monkeypatch, capsys):
    """The real run path with a synthetic screen: Guide holds and the answer is readable."""
    routines(store, "add", "check", "--text", "List missing dates.")
    planner = FakeProvider(script=['click 5 5\nanswer "Missing:\\n- a date for step 2"\n'])
    display = DisplayGeometry(1, 0, 0, 64, 48)
    grab = lambda *_: Image.new("RGB", (64, 48))  # noqa: E731
    monkeypatch.setattr(providers, "get_provider", lambda *_: planner)
    monkeypatch.setattr(displays, "pick_display", lambda _: display)
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))
    monkeypatch.setattr(backends, "make_backend", lambda *_: SimpleNamespace(name="fake", grab=grab))
    flags = ["--no-tap", "--decider", "local", "--provider", "fake:demo", "--runs-dir", str(tmp_path / "runs")]
    assert routines(store, "run", "check", *flags) == 0
    out = capsys.readouterr().out
    assert "REFUSED click 5 5: guide mode" in out
    assert out.count("Missing:\n- a date for step 2") == 1
