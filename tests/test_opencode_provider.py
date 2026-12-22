"""OpenCode provider: offline, with a fake `opencode` script."""

from __future__ import annotations

import asyncio
import json
import stat

import pytest

from freefall.providers import get_provider
from freefall.providers.base import ProviderError
from freefall.providers.opencode import AGENT, ensure_agent
from freefall.types import Frame, Message


def fake_bin(tmp_path, events, exit_code=0):
    log = tmp_path / "args.json"
    script = tmp_path / "opencode"
    lines = "\n".join(json.dumps(e) for e in events)
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"json.dump(sys.argv[1:], open({str(log)!r}, 'w'))\n"
        f"print({lines!r})\n"
        f"sys.exit({exit_code})\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script, log


async def collect(provider, **kw):
    return "".join([d async for d in provider.stream([Message("user", "hi")], **kw)])


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    return monkeypatch


def test_streams_text_with_locked_agent_and_frames(tmp_path, env):
    events = [
        {"type": "step_start", "part": {}},
        {"type": "text", "part": {"text": "click 10 20"}},
        {"type": "step_finish", "part": {"tokens": {"input": 5, "output": 3}}},
    ]
    script, log = fake_bin(tmp_path, events)
    env.setenv("FREEFALL_OPENCODE_BIN", str(script))
    p = get_provider("opencode:opencode-go/deepseek-v4.1-flash")
    out = asyncio.run(collect(p, images=[Frame(jpeg=b"\xff\xd8", width=1, height=1, t=0)]))
    assert out == "click 10 20\n"
    args = json.loads(log.read_text())
    assert args[args.index("--agent") + 1] == AGENT
    assert args[args.index("-m") + 1] == "opencode-go/deepseek-v4.1-flash"
    assert "-f" in args and "--archived" in args
    assert p.timing.input_tokens == 5
    agent = (tmp_path / "cfg" / "opencode" / "agents" / f"{AGENT}.md").read_text()
    assert '"*": deny' in agent


def test_no_text_is_an_error(tmp_path, env):
    script, _ = fake_bin(tmp_path, [{"type": "error", "error": {"message": "quota"}}], exit_code=1)
    env.setenv("FREEFALL_OPENCODE_BIN", str(script))
    with pytest.raises(ProviderError, match="quota"):
        asyncio.run(collect(get_provider("opencode:x/y")))


def test_existing_agent_file_is_kept(tmp_path):
    path = ensure_agent(str(tmp_path))
    with open(path, "w") as fh:
        fh.write("mine")
    assert ensure_agent(str(tmp_path)) == path
    assert open(path).read() == "mine"
