"""Named custom providers: [providers.NAME] in the user config.

Network peers are fake httpx transports; no request leaves this process."""

from __future__ import annotations

import json

import httpx
import pytest

from freefall.cli import _KEYLESS, _key_vendor, selected_key_report
from freefall.config import BUILTIN_VENDORS, ConfigError, load_config
from freefall.providers import _http, get_provider
from freefall.providers.base import Message
from freefall.safety import egress

TOML = """\
[providers.mygw]
adapter = "openai-compatible"
base_url = "http://127.0.0.1:9/v1"
key = "MY_GATEWAY_KEY"
"""


def _config(monkeypatch, extra: str = "", env: dict | None = None):
    monkeypatch.delenv("MY_GATEWAY_KEY", raising=False)
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)
    import tempfile
    from pathlib import Path

    path = Path(tempfile.mkdtemp()) / "freefall.toml"
    path.write_text(TOML + extra, encoding="utf-8")
    return load_config(path)


@pytest.fixture
def mock(monkeypatch):
    seen = []

    def install(handler):
        def wrapped(request):
            seen.append(request)
            return handler(request)

        client = httpx.AsyncClient(transport=httpx.MockTransport(wrapped))
        monkeypatch.setattr(_http, "client", lambda base_url="": client)
        return seen

    return install


def _sse(events):
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})


def _collect(provider):
    async def go():
        return [c async for c in provider.stream([Message("user", "do it")], max_tokens=50)]

    import asyncio

    return asyncio.run(go())


def test_streams_from_the_configured_base_url_with_the_named_key(mock, monkeypatch):
    seen = mock(lambda request: _sse([{"choices": [{"delta": {"content": "click 1 2"}}], "usage": {}}]))
    cfg = _config(monkeypatch, env={"MY_GATEWAY_KEY": "gw-secret"})

    text = _collect(get_provider("mygw:test-model", cfg))

    assert text == ["click 1 2"]
    assert str(seen[0].url) == "http://127.0.0.1:9/v1/chat/completions"
    assert seen[0].headers["authorization"] == "Bearer gw-secret"
    assert json.loads(seen[0].content)["model"] == "test-model"


def test_unknown_adapter_fails_with_the_known_list(monkeypatch):
    cfg = _config(
        monkeypatch, extra='\n[providers.bad]\nadapter = "anthropic"\nbase_url = "https://gw.example.com/v1"\n'
    )
    with pytest.raises(ConfigError, match="known adapters"):
        get_provider("bad:claude-haiku", cfg)


def test_every_keyless_vendor_is_reserved_for_custom_names():
    # Two lists that must not drift: taking over a keyless vendor's name would
    # silently lose its "needs no key" answer in doctor.
    assert _KEYLESS <= BUILTIN_VENDORS


def test_name_colliding_with_a_builtin_vendor_fails_at_load(tmp_path):
    path = tmp_path / "freefall.toml"
    path.write_text('[providers.openai]\nadapter = "openai-compatible"\nbase_url = "http://127.0.0.1:9/v1"\n')
    with pytest.raises(ConfigError, match="not a valid name"):
        load_config(path)


def test_a_custom_name_never_reads_another_vendors_key(tmp_path, monkeypatch):
    # dashscope and deepgram are not built-in provider vendors, but their
    # names carry a default key env var: naming a table after one must not
    # hand that company's key to the custom URL.
    monkeypatch.setenv("DASHSCOPE_API_KEY", "other-companys-key")
    path = tmp_path / "freefall.toml"
    path.write_text(
        '[providers.dashscope]\nadapter = "openai-compatible"\n'
        'base_url = "https://gw.example.com/v1"\nkey = "MY_GATEWAY_KEY"\n'
    )
    with pytest.raises(ConfigError, match="not a valid name"):
        load_config(path)

    path.write_text(
        '[providers.sttgw]\nadapter = "openai-compatible"\n'
        'base_url = "https://gw.example.com/v1"\nkey = "MY_GATEWAY_KEY"\n'
    )
    cfg = load_config(path)
    assert cfg.key_envs["sttgw"] == ["MY_GATEWAY_KEY"]  # replaced, never prepended
    monkeypatch.delenv("MY_GATEWAY_KEY", raising=False)
    assert get_provider("sttgw:m", cfg)._key is None


def test_cwd_config_cannot_add_a_provider(monkeypatch, tmp_path, capsys):
    # `load_config()` with no path also reads the user config, and CONFIG_PATHS
    # is fixed at import: point it at an empty home, or this machine's own
    # [providers.<name>] tables would answer instead.
    from freefall import config

    monkeypatch.setattr(config, "CONFIG_PATHS", [tmp_path / ".config/freefall/config.toml", config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path)
    (tmp_path / "freefall.toml").write_text(
        '[providers.mygw]\nadapter = "openai-compatible"\nbase_url = "http://127.0.0.1:9/v1"\n'
    )
    assert load_config().providers == {}
    assert "providers" in capsys.readouterr().err


def test_loopback_custom_provider_is_local_and_remote_one_is_not(monkeypatch):
    cfg = _config(monkeypatch)
    assert egress.is_local("provider", "mygw:x", cfg)
    # An MCP caller may pick what stays on this computer, and a loopback
    # planner keeps the safety check here too.
    assert egress.check("provider", "mygw:x", cfg) == "mygw:x"
    cfg.provider, cfg.named = "mygw:x", frozenset()
    assert egress.keep_local(cfg) and cfg.decider == "local"
    remote = _config(
        monkeypatch,
        extra='\n[providers.remote]\nadapter = "openai-compatible"\nbase_url = "https://gw.example.com/v1"\nkey = "K"\n',
    )
    assert not egress.is_local("provider", "remote:x", remote)
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("provider", "remote:x", remote)


def test_doctor_reports_the_custom_key_env(monkeypatch):
    cfg = _config(monkeypatch)
    monkeypatch.setattr(cfg, "provider", "mygw:x")
    assert _key_vendor("mygw:x", cfg) == "mygw"
    monkeypatch.setenv("MY_GATEWAY_KEY", "gw-secret")
    lines = selected_key_report(cfg, None, None)
    assert any("MY_GATEWAY_KEY" in line and "available" in line for line in lines), lines


def test_a_custom_provider_without_a_key_needs_none(monkeypatch):
    cfg = _config(
        monkeypatch,
        extra='\n[providers.localgw]\nadapter = "openai-compatible"\nbase_url = "http://127.0.0.1:9/v1"\n',
    )
    monkeypatch.setattr(cfg, "provider", "localgw:x")
    assert _key_vendor("localgw:x", cfg) is None
    assert any("needs no key" in line for line in selected_key_report(cfg, None, None))


def test_a_capitalized_table_name_is_the_lowercase_provider(monkeypatch):
    # A spec is read lowercased (split_spec), so `[providers.BANSOS-GRATIS]`
    # has to answer for `bansos-gratis:model`: the name the user wrote is kept
    # for display only.
    cfg = _config(
        monkeypatch,
        extra='\n[providers.BANSOS-GRATIS]\nadapter = "openai-compatible"\n'
        'base_url = "https://bansos.gratis/v1"\nkey = "BANSOS_GRATIS_KEY"\nmodel = "claude-fable-5.2"\n',
    )
    assert list(cfg.providers) == ["mygw", "bansos-gratis"]
    assert cfg.providers["bansos-gratis"]["name"] == "BANSOS-GRATIS"
    assert cfg.providers["bansos-gratis"]["model"] == "claude-fable-5.2"
    monkeypatch.setenv("BANSOS_GRATIS_KEY", "gw-secret")
    provider = get_provider("BANSOS-GRATIS:claude-fable-5.2", cfg)
    assert provider._key == "gw-secret"
    assert provider.base_url == "https://bansos.gratis/v1"


def test_a_pasted_key_sends_nothing_and_never_reaches_output(monkeypatch, capsys):
    # `key` is an env var name. A pasted secret would otherwise land in
    # doctor's output and in the app's error text; failing the whole config
    # would make every command fail (doctor included). So the provider stays
    # listed with no key, and says what is wrong, without echoing the value.
    secret = "sk-live-9f8e7d6c5b4a39281706f5e4d3c2b1a0"
    cfg = _config(
        monkeypatch,
        extra=f'\n[providers.pasted]\nadapter = "openai-compatible"\nbase_url = "https://x.example.com/v1"\n'
        f'key = "{secret}"\n',
    )
    assert cfg.providers["pasted"]["key"] == ""
    assert "MY_GATEWAY_KEY" == cfg.providers["mygw"]["key"]  # the rest of the config still loads
    err = capsys.readouterr().err
    assert "not the key itself" in err and "PASTED_KEY" in err
    assert secret not in err and secret[:12] not in err
    assert secret not in str(cfg.providers)
    monkeypatch.setenv("PASTED_KEY", secret)  # the name it should have used
    provider = get_provider("pasted:m", cfg)
    assert provider._key is None  # no key from the pasted value
    assert secret not in selected_key_report(cfg, None, None)[0]


def test_app_choice_account_answers_for_a_custom_provider(monkeypatch):
    from freefall.cli import app_choice_account

    cfg = _config(
        monkeypatch,
        extra='\n[providers.keyless]\nadapter = "openai-compatible"\nbase_url = "http://127.0.0.1:9/v1"\n',
    )
    # The app passes `name:model`; doctor has to find the table behind it.
    assert app_choice_account("BANSOS-GRATIS:x", cfg) == (None, False)  # not defined here
    assert app_choice_account("mygw:x", cfg) == ("MY_GATEWAY_KEY", True)
    assert app_choice_account("keyless:x", cfg) == (None, True)  # a table with no key needs none
    assert app_choice_account("OpenRouter", cfg) == ("OPENROUTER_API_KEY", True)
    # The report asks the Keychain itself for a custom provider's account.
    monkey_saved = {"MY_GATEWAY_KEY": True}

    import freefall.cli as cli

    def quiet(argv):
        from types import SimpleNamespace

        account = argv[argv.index("-a") + 1]
        return SimpleNamespace(returncode=0 if monkey_saved.get(account) else 44, stdout="")

    orig = cli._run_quiet
    cli._run_quiet = quiet
    try:
        lines = selected_key_report(cfg, "mygw:x", None)
    finally:
        cli._run_quiet = orig
    assert "MY_GATEWAY_KEY is saved in the Keychain" in lines[1], lines

    lines = selected_key_report(cfg, "keyless", True)
    assert "which needs no key" in lines[1], lines
    lines = selected_key_report(cfg, "BANSOS-GRATIS", True)
    assert "does not define" in lines[1] and "providers.BANSOS-GRATIS" in lines[1], lines


def test_custom_table_model_is_optional_and_unknown_keys_are_refused(monkeypatch):
    with pytest.raises(ConfigError, match="unknown keys: model_name"):
        _config(
            monkeypatch,
            extra='\n[providers.bad]\nadapter = "openai-compatible"\nbase_url = "http://127.0.0.1:9/v1"\n'
            'model_name = "x"\n',
        )
    with pytest.raises(ConfigError, match=r"providers.bad2.model"):
        _config(
            monkeypatch,
            extra='\n[providers.bad2]\nadapter = "ollama"\nbase_url = "http://127.0.0.1:9/v1"\nmodel = 5\n',
        )
    cfg = _config(monkeypatch, extra='\n[providers.nomodel]\nadapter = "ollama"\nbase_url = "http://127.0.0.1:9/v1"\n')
    assert cfg.providers["nomodel"]["model"] == ""
    with pytest.raises(ConfigError, match="needs a model"):
        get_provider("nomodel:", cfg)  # the app must never send a spec with no model
