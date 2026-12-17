"""claude-code: provider. A fake `claude` script stands in for the real CLI."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import textwrap

import pytest

from freefall.providers import get_provider
from freefall.providers import claude_code as cc
from freefall.providers.base import ProviderError
from freefall.types import Frame, Message


def _fake_cli(tmp_path, events: list[dict], exit_code: int = 0, record: bool = True):
    folder = tmp_path / "bin"
    folder.mkdir(mode=0o755)
    log = tmp_path / "seen.json"
    lines = "\n".join(json.dumps(e) for e in events)
    script = folder / "claude"
    script.write_text(
        textwrap.dedent(
            f"""\
            #!/usr/bin/env python3
            import json, os, sys
            stdin = sys.stdin.read()
            if {record!r}:
                json.dump({{"argv": sys.argv[1:], "stdin": stdin, "cwd": os.getcwd(),
                           "env": sorted(os.environ)}}, open({str(log)!r}, "w"))
            sys.stdout.write({lines!r} + "\\n")
            sys.exit({exit_code})
            """
        )
    )
    script.chmod(0o755)
    return str(script), log


def _delta(text):
    return {
        "type": "stream_event",
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
    }


INIT = {"type": "system", "subtype": "init", "tools": [], "mcp_servers": []}
STOP = {"type": "stream_event", "event": {"type": "message_stop"}}


async def _collect(provider, **kw):
    return [d async for d in provider.stream(**kw)]


def _provider(monkeypatch, path):
    monkeypatch.setenv("FREEFALL_CLAUDE_BIN", path)
    return get_provider("claude-code:claude-haiku-5-5")


def test_spec_without_model_uses_default():
    p = get_provider("claude-code:")
    assert p.name == f"claude-code:{cc.DEFAULT_MODEL}"


def test_streams_text_and_locks_cli_down(tmp_path, monkeypatch):
    path, log = _fake_cli(tmp_path, [INIT, _delta("click 10 20\n"), _delta('type "hi"\n'), STOP])
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-real")
    p = _provider(monkeypatch, path)
    frame = Frame(jpeg=b"\xff\xd8jpeg", width=10, height=10, t=0.0)
    msgs = [Message("system", "SYS"), Message("user", "first"), Message("assistant", "ok"), Message("user", "now")]
    out = asyncio.run(_collect(p, messages=msgs, images=[frame]))
    assert "".join(out) == 'click 10 20\ntype "hi"\n'
    seen = json.loads(log.read_text())
    argv = seen["argv"]
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert "--strict-mcp-config" in argv and "--no-session-persistence" in argv
    assert argv[argv.index("--system-prompt") + 1] == "SYS"
    assert argv[argv.index("--model") + 1] == "claude-haiku-5-5"
    assert "ANTHROPIC_API_KEY" not in seen["env"]
    turn = json.loads(seen["stdin"])
    blocks = turn["message"]["content"]
    assert blocks[0]["type"] == "image"
    assert "Earlier in this conversation" in blocks[-1]["text"] and blocks[-1]["text"].endswith("now")
    assert os.path.basename(seen["cwd"]).startswith("freefall-claude-")


def test_tools_reported_fail_closed(tmp_path, monkeypatch):
    path, _ = _fake_cli(tmp_path, [{**INIT, "tools": ["Bash"]}, _delta("click 1 1\n"), STOP])
    with pytest.raises(ProviderError, match="tools"):
        asyncio.run(_collect(_provider(monkeypatch, path), messages=[Message("user", "x")]))


def test_tool_use_block_fails_closed(tmp_path, monkeypatch):
    ev = {"type": "stream_event", "event": {"type": "content_block_start", "content_block": {"type": "tool_use"}}}
    path, _ = _fake_cli(tmp_path, [INIT, ev, STOP])
    with pytest.raises(ProviderError, match="tool"):
        asyncio.run(_collect(_provider(monkeypatch, path), messages=[Message("user", "x")]))


def test_signed_out_result_says_how_to_sign_in(tmp_path, monkeypatch):
    path, _ = _fake_cli(tmp_path, [INIT, {"type": "result", "is_error": True, "result": "Not logged in"}], 1)
    with pytest.raises(ProviderError, match="not signed in"):
        asyncio.run(_collect(_provider(monkeypatch, path), messages=[Message("user", "x")]))


def test_no_answer_is_an_error(tmp_path, monkeypatch):
    path, _ = _fake_cli(tmp_path, [INIT], 1)
    with pytest.raises(ProviderError, match="without an answer"):
        asyncio.run(_collect(_provider(monkeypatch, path), messages=[Message("user", "x")]))


def test_missing_or_untrusted_cli_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEFALL_CLAUDE_BIN", "relative/claude")
    assert cc.find_claude() is None
    path, _ = _fake_cli(tmp_path, [INIT])
    os.chmod(path, os.stat(path).st_mode | stat.S_IWOTH)
    monkeypatch.setenv("FREEFALL_CLAUDE_BIN", path)
    assert cc.find_claude() is None
    with pytest.raises(ProviderError, match="trusted Claude Code"):
        asyncio.run(_collect(get_provider("claude-code:x"), messages=[Message("user", "x")]))
