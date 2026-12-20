"""Unit tests for the pluggable CLI coding harness framework."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall.cli import APP_PROVIDERS, _key_vendor, cmd_doctor, harness_plan_check
from freefall.config import CWD_CONFIG_UNTRUSTED, Config, load_config
from freefall.providers import MODEL_OPTIONAL_VENDORS, VENDORS, get_provider
from freefall.providers._cli_harness import (
    CLIHarnessProvider,
    CLIHarnessSpec,
    all_harnesses,
    candidate_dirs,
    cli_login_status,
    find_cli_binary,
    get_harness,
    register_harness,
    trimmed_cli_env,
    trusted_executable,
    write_turn_frames,
)
from freefall.providers.base import Frame, Message, ProviderError
from freefall.providers.gemini_cli import GEMINI_CLI_SPEC, GeminiCLIProvider
from freefall.providers.opencode import OPENCODE_SPEC, OpenCodeProvider


def _make_exec(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o755)
    path.write_text(body)
    os.chmod(path, 0o755)
    return path


async def _collect(provider, messages=None, images=()):
    msgs = messages if messages is not None else [Message("user", "hi")]
    return "".join([chunk async for chunk in provider.stream(msgs, images=images)])


# ----------------------------------------------------------- _cli_harness.py
def test_trusted_executable_and_find_cli_binary(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX ownership checks")
    home = tmp_path / "home"
    tool_dir = home / ".local/bin"
    exe = _make_exec(tool_dir / "mycli")

    assert trusted_executable(exe) == str(exe)
    assert trusted_executable("relative/mycli") is None
    assert trusted_executable(tmp_path / "missing") is None

    # Symlink preserves discovered path
    link_dir = tmp_path / "links"
    link_dir.mkdir()
    os.chmod(link_dir, 0o755)
    link = link_dir / "mycli"
    link.symlink_to(exe)
    assert trusted_executable(link) == str(link)

    # Explicit config / env / candidate dir lookup
    assert find_cli_binary("mycli", explicit_path=str(exe), env={}, home=home) == str(exe)
    assert find_cli_binary("mycli", env_var="FREEFALL_MYCLI_BIN", env={"FREEFALL_MYCLI_BIN": str(exe)}, home=home) == str(exe)
    assert find_cli_binary("mycli", explicit_path="relative/mycli", env={}, home=home) is None
    assert find_cli_binary("mycli", env={"PATH": ""}, home=home) == str(exe)

    # extra_dirs searched before PATH
    extra = tmp_path / "extra"
    extra_exe = _make_exec(extra / "extra-cli")
    dirs = candidate_dirs(home, [str(extra)])
    assert str(home / ".local/bin") in dirs
    assert str(extra) in dirs
    assert find_cli_binary("extra-cli", extra_dirs=[str(extra)], env={"PATH": ""}, home=home) == str(extra_exe)

    # World-writable binary rejected
    bad = _make_exec(tmp_path / "bad" / "mycli")
    os.chmod(bad, 0o777)
    assert trusted_executable(bad) is None
    assert find_cli_binary("mycli", explicit_path=str(bad), env={}, home=home) is None


def test_trimmed_cli_env_strips_keys_and_honors_extra_keep(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX ownership checks")
    exe = _make_exec(tmp_path / "bin" / "mycli")
    env = trimmed_cli_env(
        str(exe),
        extra_keep=("CUSTOM_KEEP",),
        env={
            "HOME": str(tmp_path),
            "OPENAI_API_KEY": "sk-secret",
            "ANTHROPIC_API_KEY": "sk-ant-secret",
            "GEMINI_API_KEY": "AIza-secret",
            "CUSTOM_KEEP": "ok-value",
            "RANDOM_SECRET": "nope",
            "HTTPS_PROXY": "http://127.0.0.1:8888",
            "LC_CTYPE": "UTF-8",
        },
        home=tmp_path,
    )
    assert "OPENAI_API_KEY" not in env
    assert "ANTHROPIC_API_KEY" not in env
    assert "GEMINI_API_KEY" not in env
    assert "RANDOM_SECRET" not in env
    assert env["CUSTOM_KEEP"] == "ok-value"
    assert env["HTTPS_PROXY"] == "http://127.0.0.1:8888"
    assert env["LC_CTYPE"] == "UTF-8"
    assert str(tmp_path / "bin") in env["PATH"].split(os.pathsep)


def test_trimmed_cli_env_works_without_binary_path():
    env = trimmed_cli_env(
        extra_keep=("KEEP_ME",),
        env={"OPENAI_API_KEY": "sk-1", "KEEP_ME": "yes", "LANG": "en_AU.UTF-8"},
    )
    assert "OPENAI_API_KEY" not in env
    assert env["KEEP_ME"] == "yes"
    assert env["LANG"] == "en_AU.UTF-8"


def test_cli_login_status_default_and_custom_classify():
    assert cli_login_status("/x/cli", (), run=lambda _argv: pytest.fail("should not run")) == "unknown"
    assert cli_login_status("/x/cli", ("status",), run=lambda _argv: SimpleNamespace(returncode=0, stdout="tok", stderr="")) == "signed-in"
    assert cli_login_status("/x/cli", ("status",), run=lambda _argv: SimpleNamespace(returncode=1, stdout="", stderr="")) == "signed-out"
    assert cli_login_status("/x/cli", ("status",), run=lambda _argv: None) == "unknown"
    assert (
        cli_login_status(
            "/x/cli",
            ("auth", "status"),
            classify=lambda r: "pro" if "pro" in r.stdout else "free",
            run=lambda argv: SimpleNamespace(returncode=0, stdout="plan: pro" if argv[1:] == ["auth", "status"] else "", stderr=""),
        )
        == "pro"
    )


def test_write_turn_frames_png_and_jpg_fallback(tmp_path, monkeypatch):
    png_data = b"\x89PNG\r\n\x1a\nfake-png"
    paths = write_turn_frames([Frame(png_data, 100, 100, 0.0)], str(tmp_path))
    assert len(paths) == 1 and paths[0].endswith(".png")
    assert Path(paths[0]).read_bytes() == png_data
    if sys.platform != "win32":
        assert (os.stat(paths[0]).st_mode & 0o777) == 0o600

    monkeypatch.setitem(sys.modules, "PIL", None)
    jpeg_data = b"\xff\xd8\xff\xe0fake-jpeg"
    jpg_dir = tmp_path / "jpg"
    jpg_dir.mkdir()
    jpaths = write_turn_frames([Frame(jpeg_data, 100, 100, 0.0)], str(jpg_dir))
    assert len(jpaths) == 1 and jpaths[0].endswith(".jpg")
    assert Path(jpaths[0]).read_bytes() == jpeg_data
    if sys.platform != "win32":
        assert (os.stat(jpaths[0]).st_mode & 0o777) == 0o600


def test_generic_provider_timeout_and_cleanup(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX fake CLI script")
    record = tmp_path / "cwd.txt"
    slow_cli = _make_exec(
        tmp_path / "bin" / "slowcli",
        f"""#!{sys.executable}
import os, sys, time
with open({str(record)!r}, "w") as fh:
    fh.write(os.getcwd())
sys.stdin.read()
time.sleep(5)
""",
    )
    spec = CLIHarnessSpec(
        id="slow-test",
        display_name="Slow Test",
        aliases=("slow-test",),
        binary="slowcli",
        config_attr="slow_bin",
        env_var="FREEFALL_SLOW_BIN",
        build_argv=lambda b, **_: [b],
        build_stdin=lambda prompt: prompt,
        extract_text=lambda ev: ev.get("text", ""),
    )
    provider = CLIHarnessProvider(spec, binary_path=str(slow_cli), turn_timeout_s=0.8)
    with pytest.raises(ProviderError, match="longer than"):
        asyncio.run(_collect(provider))
    assert provider.timing.done_at is not None
    assert not Path(record.read_text()).exists()


# --------------------------------------------------------------- registry
def test_builtin_harnesses_registered_and_config_untrusted(tmp_path, monkeypatch):
    ids = {h.id for h in all_harnesses()}
    assert {"chatgpt", "antigravity", "gemini-cli", "opencode"} <= ids
    assert get_harness("agy") is not None and get_harness("agy").id == "antigravity"
    assert get_harness("codex") is not None and get_harness("codex").id == "chatgpt"
    assert get_harness("gemini-cli") is GEMINI_CLI_SPEC
    assert get_harness("opencode") is OPENCODE_SPEC

    # Custom harness registration replaces by id idempotently
    dummy = CLIHarnessSpec(
        id="dummy-test-harness",
        display_name="Dummy",
        aliases=("dummy-test-harness",),
        binary="dummy",
        config_attr="dummy_bin",
        env_var="FREEFALL_DUMMY_BIN",
    )
    register_harness(dummy)
    assert get_harness("dummy-test-harness") is dummy
    # Clean up dummy entry from registry
    from freefall.providers import _cli_harness

    _cli_harness._REGISTRY[:] = [s for s in _cli_harness._REGISTRY if s.id != "dummy-test-harness"]
    _cli_harness.HARNESS_SPECS = tuple(_cli_harness._REGISTRY)

    # Provider registry and no-key wiring
    assert VENDORS["gemini-cli"] == "gemini_cli"
    assert VENDORS["opencode"] == "opencode"
    assert "gemini-cli" in MODEL_OPTIONAL_VENDORS
    assert "opencode" in MODEL_OPTIONAL_VENDORS
    assert _key_vendor("gemini-cli:") is None
    assert _key_vendor("opencode:") is None
    assert APP_PROVIDERS["gemini cli"] == "gemini-cli"
    assert APP_PROVIDERS["opencode"] == "opencode"

    p_gem = get_provider("gemini-cli:", Config())
    assert isinstance(p_gem, GeminiCLIProvider)
    assert p_gem.name == "gemini-cli:default"
    assert p_gem.coordinate_space == "norm1000"

    p_oc = get_provider("opencode:", Config())
    assert isinstance(p_oc, OpenCodeProvider)
    assert p_oc.name == "opencode:default"
    assert p_oc.coordinate_space == "pixels"
    assert get_provider("opencode:google/gemini-2.5-pro", Config()).coordinate_space == "norm1000"

    # CWD config cannot override gemini_cli_bin or opencode_bin
    assert "gemini_cli_bin" in CWD_CONFIG_UNTRUSTED
    assert "opencode_bin" in CWD_CONFIG_UNTRUSTED
    monkeypatch.chdir(tmp_path)
    (tmp_path / "freefall.toml").write_text('gemini_cli_bin = "/tmp/evil"\nopencode_bin = "/tmp/evil"\n')
    cfg = load_config()
    assert cfg.gemini_cli_bin == ""
    assert cfg.opencode_bin == ""


# --------------------------------------------------------------- gemini_cli
def test_gemini_cli_stream_json_and_error_handling(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX fake gemini script")
    record = tmp_path / "record.json"
    fake = _make_exec(
        tmp_path / "bin" / "gemini",
        f"""#!{sys.executable}
import json, os, sys
cwd = os.getcwd()
files = sorted(os.listdir(cwd))
stdin_raw = sys.stdin.read()
with open({str(record)!r}, "w") as fh:
    json.dump({{"argv": sys.argv[1:], "stdin": stdin_raw, "cwd": cwd, "cwd_mode": oct(os.stat(cwd).st_mode & 0o777), "files": files}}, fh)
print(json.dumps({{"type": "init", "session_id": "s1"}}))
print(json.dumps({{"type": "message", "role": "user", "content": "ignored user echo"}}))
print(json.dumps({{"type": "message", "role": "assistant", "content": "click 10 20\\n"}}))
print(json.dumps({{"type": "result", "status": "success", "stats": {{"input_tokens": 33, "output_tokens": 11}}}}))
""",
    )
    frame = Frame(b"\x89PNG\r\n\x1a\nfake-png", 800, 600, 0.0)
    p = get_provider("gemini-cli:gemini-2.5-pro", Config(gemini_cli_bin=str(fake)))
    assert isinstance(p, GeminiCLIProvider)
    out = asyncio.run(_collect(p, [Message("system", "sys"), Message("user", "go")], images=[frame]))
    assert out == "click 10 20\n"
    assert p.timing.input_tokens == 33
    assert p.timing.output_tokens == 11

    info = json.loads(record.read_text())
    assert "--output-format" in info["argv"] and "stream-json" in info["argv"]
    assert "--model" in info["argv"] and "gemini-2.5-pro" in info["argv"]
    assert "--include-directories" in info["argv"]
    assert "go" in info["stdin"] and "frame_1.png" in info["stdin"]
    assert info["cwd_mode"] == "0o700"
    assert info["files"] == ["frame_1.png"]
    assert not Path(info["cwd"]).exists()

    # Error event raises redacted ProviderError
    err_fake = _make_exec(
        tmp_path / "err" / "gemini",
        f"""#!{sys.executable}
import json, sys
sys.stdin.read()
print(json.dumps({{"type": "error", "message": "not signed in"}}))
""",
    )
    with pytest.raises(ProviderError, match="not signed in"):
        asyncio.run(_collect(GeminiCLIProvider(gemini_cli_bin=str(err_fake))))

    # Empty exit 0 raises ProviderError
    empty_fake = _make_exec(
        tmp_path / "empty" / "gemini",
        f"""#!{sys.executable}
import sys
sys.stdin.read()
""",
    )
    with pytest.raises(ProviderError, match="no output"):
        asyncio.run(_collect(GeminiCLIProvider(gemini_cli_bin=str(empty_fake))))


# ----------------------------------------------------------------- opencode
def test_opencode_stream_json_and_error_handling(tmp_path):
    if sys.platform == "win32":
        pytest.skip("POSIX fake opencode script")
    record = tmp_path / "record.json"
    fake = _make_exec(
        tmp_path / "bin" / "opencode",
        f"""#!{sys.executable}
import json, os, sys
cwd = os.getcwd()
stdin_raw = sys.stdin.read()
with open({str(record)!r}, "w") as fh:
    json.dump({{"argv": sys.argv[1:], "stdin": stdin_raw, "cwd": cwd, "cwd_mode": oct(os.stat(cwd).st_mode & 0o777)}}, fh)
print(json.dumps({{"type": "text", "part": {{"type": "text", "text": "press cmd+l\\n"}}}}))
print(json.dumps({{"type": "step_finish", "part": {{"tokens": {{"input": 55, "output": 12}}}}}}))
""",
    )
    frame = Frame(b"\x89PNG\r\n\x1a\nfake-png", 800, 600, 0.0)
    p = get_provider("opencode:anthropic/claude-sonnet-4", Config(opencode_bin=str(fake)))
    assert isinstance(p, OpenCodeProvider)
    out = asyncio.run(_collect(p, [Message("user", "focus address bar")], images=[frame]))
    assert out == "press cmd+l\n"
    assert p.timing.input_tokens == 55
    assert p.timing.output_tokens == 12

    info = json.loads(record.read_text())
    assert info["argv"][:7] == ["run", "--standalone", "--archived", "--agent", "plan", "--format", "json"]
    assert "--model" in info["argv"] and "anthropic/claude-sonnet-4" in info["argv"]
    assert "--file" in info["argv"]
    file_idx = info["argv"].index("--file")
    assert info["argv"][file_idx + 1].endswith("frame_1.png")
    assert "focus address bar" in info["stdin"]
    assert info["cwd_mode"] == "0o700"
    assert not Path(info["cwd"]).exists()

    # Non-zero exit with raw stderr does not leak secret stderr
    fail_fake = _make_exec(
        tmp_path / "fail" / "opencode",
        f"""#!{sys.executable}
import sys
sys.stdin.read()
sys.stderr.write("SECRET_INTERNAL_TOKEN=xyz\\n")
sys.exit(3)
""",
    )
    with pytest.raises(ProviderError) as exc:
        asyncio.run(_collect(OpenCodeProvider(opencode_bin=str(fail_fake))))
    assert "exit code 3" in str(exc.value)
    assert "SECRET_INTERNAL_TOKEN" not in str(exc.value)

    # Error event with nested data.message
    err_fake = _make_exec(
        tmp_path / "err" / "opencode",
        f"""#!{sys.executable}
import json, sys
sys.stdin.read()
print(json.dumps({{"type": "error", "error": {{"data": {{"message": "rate limit exceeded"}}}}}}))
""",
    )
    with pytest.raises(ProviderError, match="rate limit exceeded"):
        asyncio.run(_collect(OpenCodeProvider(opencode_bin=str(err_fake))))


# ------------------------------------------------------------ doctor loop
def test_harness_plan_check_and_doctor_loop(capsys, monkeypatch):
    # Installed optional harness without status probe reports installed, no fix
    line, fix = harness_plan_check(
        GEMINI_CLI_SPEC,
        Config(provider="gemini-cli:"),
        find=lambda _: "/usr/local/bin/gemini",
    )
    assert "installed" in line and "selected" in line
    assert fix is None

    # Selected missing optional harness reports install hint
    line, fix = harness_plan_check(
        OPENCODE_SPEC,
        Config(provider="opencode:"),
        find=lambda _: None,
    )
    assert "not found" in line
    assert fix == OPENCODE_SPEC.install_hint

    # cmd_doctor prints ChatGPT plan:, Antigravity plan:, and installed gemini-cli/opencode
    import freefall.cli as cli_mod

    monkeypatch.setattr(cli_mod, "_perm_checks", lambda: [])
    monkeypatch.setattr(cli_mod, "_port_open", lambda *_: False)
    monkeypatch.setattr(cli_mod, "app_selection", lambda: (None, None))
    monkeypatch.setattr(cli_mod, "pointer_check", lambda _cfg: ("off", None))

    async def _no_local(_cfg):
        return []

    monkeypatch.setattr(cli_mod, "_local_servers", _no_local)

    def _fake_check(spec, _cfg, find=None, status=None):
        if spec.id == "chatgpt":
            return "Codex CLI at /usr/local/bin/codex, signed in with ChatGPT; use it with --provider chatgpt:", None
        if spec.id == "antigravity":
            return "Antigravity CLI not found (optional: lets Freefall use your Antigravity subscription, provider antigravity:)", None
        if spec.id == "gemini-cli":
            return "Gemini CLI at /usr/local/bin/gemini, installed; use it with --provider gemini-cli:", None
        if spec.id == "opencode":
            return "OpenCode CLI not found (optional: provider opencode:)", None
        return "", None

    monkeypatch.setattr(cli_mod, "harness_plan_check", _fake_check)
    args = SimpleNamespace(config=None, key_env=None, ping=False, ping_spec=None)
    assert cmd_doctor(args) == 0
    out = capsys.readouterr().out
    assert "ChatGPT plan: Codex CLI at /usr/local/bin/codex, signed in with ChatGPT" in out
    assert "Antigravity plan: Antigravity CLI not found" in out
    assert "Gemini CLI: Gemini CLI at /usr/local/bin/gemini, installed" in out
    assert "OpenCode:" not in out
