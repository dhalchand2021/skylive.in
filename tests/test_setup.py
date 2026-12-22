"""Models and sharing: pickers, the disclosure and re-consent, diagnostics.

No provider is called, no key is read and no CLI runs: the agent probe and the
cloudflared lookup are replaced, and key values exist only in the environment
dicts to prove they never show up in the report."""

from __future__ import annotations

import json

from freefall import accounts, cli, setup

NO_AGENTS = {"codex": "missing", "claude": "missing", "antigravity": "missing"}


def fake_report(**kwargs):
    kwargs.setdefault("detect", lambda **k: dict(NO_AGENTS))
    kwargs.setdefault("find", lambda env=None, home=None: None)
    kwargs.setdefault("env", {})
    return setup.report(**kwargs)


def test_providers_name_their_key_and_default_model():
    names = [p.name for p in setup.PROVIDERS]
    assert names[:5] == ["OpenRouter", "OpenAI", "Anthropic", "Gemini", "DeepSeek"]
    assert names[5:] == ["Local", "ChatGPT plan", "Demo"]
    by = {p.name: p for p in setup.PROVIDERS}
    assert by["OpenAI"].key_account == "OPENAI_API_KEY"
    assert by["Local"].key_account is None and by["Local"].vendor == "ollama"
    assert by["Demo"].vendor == "fake" and by["Demo"].key_account is None
    assert by["ChatGPT plan"].vendor == "chatgpt" and by["ChatGPT plan"].key_account is None
    assert setup.provider_spec("OpenRouter", "") == "openrouter:google/gemini-3.1-flash-lite"
    assert setup.provider_spec("OpenAI", "gpt-6-luna") == "openai:gpt-6-luna"
    assert setup.provider_spec("gemini:gemini-3.1-flash-lite", "") == "gemini:gemini-3.1-flash-lite"
    assert setup.provider_named("openai").name == "OpenAI"


def test_recipients_name_the_planner_model_and_live_companies():
    assert setup.recipients("OpenAI") == ["OpenAI"]
    assert setup.recipients("Demo") == []
    assert setup.recipients("Local") == []
    assert setup.recipients("Local", local_base_url="http://gpu-box.lan:11434/v1") == [
        "the Ollama server at gpu-box.lan"
    ]
    assert setup.recipients("Local", local_base_url="http://127.0.0.1:11434/v1") == []
    assert setup.local_server("http://localhost:11434/v1") is None
    assert setup.local_server("not a url") == "the Ollama server at not a url"
    assert setup.recipients("OpenRouter", "google/gemini-3.1-flash-lite") == ["OpenRouter (Google model)"]
    assert setup.recipients("OpenRouter", "openai/gpt-6-luna") == ["OpenRouter (OpenAI model)"]
    assert setup.recipients("OpenAI", live_provider="gemini-live:gemini-4-live") == ["OpenAI", "Google"]
    assert setup.recipients("OpenAI", live_provider="gemini-live:gemini-4-live", voice_local=True) == ["OpenAI"]
    assert setup.recipients("Demo", openai_key=True) == ["OpenAI"]
    assert setup.recipients("ChatGPT plan") == ["OpenAI"]
    assert setup.recipients("OpenAI", "gpt-6-luna", openai_key=True) == ["OpenAI"]  # named once
    assert setup.is_loopback("127.0.0.1") and setup.is_loopback("[::1]") and not setup.is_loopback("gpu-box.lan")


def test_disclosure_text_and_list():
    assert setup.list_names([]) == ""
    assert setup.list_names(["OpenAI"]) == "OpenAI"
    assert setup.list_names(["OpenRouter (Google model)", "OpenAI"]) == "OpenRouter (Google model) and OpenAI"
    assert setup.list_names(["OpenRouter", "Google", "OpenAI"]) == "OpenRouter, Google and OpenAI"
    assert "on this PC only" in setup.first_run_text([])
    text = setup.first_run_text(["OpenAI", "Google"])
    assert "sends your screen, your voice and the text of the app you are using to OpenAI and Google" in text
    voice = setup.first_run_text(["OpenAI"], voice_local=True)
    assert "Your voice stays on this PC" in voice
    assert "sends your screen and the text of the app you are using to OpenAI" in voice
    assert "sends your screen, your voice" not in voice
    assert "Memory is on" in setup.first_run_text(["OpenAI"], memory_on=True)
    assert "~/.freefall" in setup.first_run_text([], memory_on=True)


def test_consent_asks_again_when_a_recipient_changes():
    c = setup.Consent()
    assert not c.covers([])  # the first acceptance is needed even with nobody named
    assert c.unaccepted(["OpenAI"]) == ["OpenAI"]
    c = c.accept([])
    assert c.covers([]) and not c.covers(["OpenAI"])
    assert c.unaccepted(["OpenAI"]) == ["OpenAI"]
    c = c.accept(["OpenAI"])
    assert c.covers(["OpenAI"])
    assert c.unaccepted(["OpenAI", "Google"]) == ["Google"]
    assert setup.new_recipients_line([]) is None
    assert setup.new_recipients_line(["Google"]) == "New since you last agreed: Google."
    assert setup.Consent.parse(None) == setup.Consent()
    assert setup.Consent.parse("") == setup.Consent(frozenset())
    assert setup.Consent.parse("").stored() == ""
    assert setup.Consent.parse("OpenAI, Google").accepted == frozenset({"OpenAI", "Google"})
    assert setup.Consent.parse("Google,OpenAI").stored() == "Google,OpenAI"
    assert setup.Consent.parse("Google,OpenAI").accept(["Meta"]).stored() == "Google,Meta,OpenAI"


def test_decider_options_follow_the_selected_model():
    specs = [d.spec for d in setup.decider_options("OpenRouter", "google/gemini-3.1-flash-lite")]
    assert specs == [
        "local",
        "structured:openrouter:google/gemini-3.1-flash-lite",
        "openai:gpt-6-luna",
        "jev:openrouter:typesafe/jev-1.14",
        "jev",
    ]
    for provider in ("Demo", "Local", "ChatGPT plan"):
        assert [d.spec for d in setup.decider_options(provider)] == [
            "local",
            "openai:gpt-6-luna",
            "jev:openrouter:typesafe/jev-1.14",
            "jev",
        ]
    assert setup.decider_key("local") is None
    assert setup.decider_key("openai:gpt-6-luna") == "OPENAI_API_KEY"
    assert setup.decider_key("structured:openrouter:google/gemini-3.1-flash-lite") == "OPENROUTER_API_KEY"
    assert setup.decider_key("jev:openrouter:typesafe/jev-1.14") == "OPENROUTER_API_KEY"
    assert setup.decider_key("jev") == "TYPESAFE_API_KEY"
    assert setup.decider_key("fake") is None


def test_key_status_reports_names_only():
    keys = setup.key_status(["OPENAI_API_KEY"], env={"GEMINI_API_KEY": "value-that-must-not-show"})
    assert keys["saved"] == ["OPENAI_API_KEY"]
    assert keys["environment"] == ["GEMINI_API_KEY"]
    assert "ANTHROPIC_API_KEY" in keys["missing"] and "OPENROUTER_API_KEY" in keys["missing"]
    assert "value-that-must-not-show" not in repr(keys)
    # The app's store wins over an environment variable, and aliases count.
    env = {"ANTHROPIC_API_KEY": "x", "CLAUDE_API_KEY": "y", "GOOGLE_API_KEY": "z"}
    keys = setup.key_status(["ANTHROPIC_API_KEY"], env=env)
    assert keys["saved"] == ["ANTHROPIC_API_KEY"]
    assert "GEMINI_API_KEY" in keys["environment"] and "ANTHROPIC_API_KEY" not in keys["environment"]


def test_report_has_no_secret_values_and_asks_again():
    r = fake_report(
        provider="OpenRouter",
        model="google/gemini-3.2-flash",
        decider="structured:openrouter:google/gemini-3.2-flash",
        saved=["OPENROUTER_API_KEY"],
        env={"ANTHROPIC_API_KEY": "sk-ant-secret-value"},
        detect=lambda **k: {"codex": "signed-in", "claude": "missing", "antigravity": "missing"},
        tunnel_url="wss://abc.trycloudflare.com",
    )
    assert "sk-ant-secret-value" not in repr(r)
    sel = r["selected"]
    assert sel["provider"] == "OpenRouter" and sel["spec"] == "openrouter:google/gemini-3.2-flash"
    assert sel["model"] == "google/gemini-3.2-flash"
    assert sel["decider"] == "structured:openrouter:google/gemini-3.2-flash"
    assert not sel["needs_key"] and not sel["decider_needs_key"]
    assert r["keys"]["saved"] == ["OPENROUTER_API_KEY"]
    assert r["agents"]["codex"] == "signed-in"
    assert [p["name"] for p in r["permissions"]] == ["Screen capture", "Input injection", "Microphone"]
    assert r["permissions"][0]["status"] == "ok"
    assert r["disclosure"]["recipients"] == ["OpenRouter (Google model)"]
    assert r["disclosure"]["unaccepted"] == ["OpenRouter (Google model)"]
    assert "OpenRouter (Google model)" in r["disclosure"]["text"]
    assert r["disclosure"]["accepted"] is None
    mcp = r["mcp"]
    assert mcp["cloudflared"] is None
    assert [a["id"] for a in mcp["agents"]] == ["freemilk", "hark"]
    assert "token is missing" in mcp["issue"]
    # Accepting the disclosure covers that recipient; a new one asks again.
    consent = setup.Consent.parse("OpenRouter (Google model)")
    r = fake_report(provider="OpenRouter", model="google/gemini-3.2-flash", consent=consent)
    assert r["disclosure"]["unaccepted"] == [] and r["disclosure"]["accepted"] == ["OpenRouter (Google model)"]
    r = fake_report(provider="OpenAI", consent=consent)
    assert r["disclosure"]["unaccepted"] == ["OpenAI"]
    assert r["disclosure"]["new_line"] == "New since you last agreed: OpenAI."
    # A Demo with a saved OpenAI key still names OpenAI (speech and the safety check).
    r = fake_report(provider="Demo", saved=["OPENAI_API_KEY"])
    assert r["disclosure"]["recipients"] == ["OpenAI"]
    # A key that is only in the environment is not one the user saved: the
    # disclosure counts what the app stores (as macOS and the tray app do).
    r = fake_report(provider="OpenRouter", env={"OPENAI_API_KEY": "sk-not-saved"})
    assert r["disclosure"]["recipients"] == ["OpenRouter"]
    # Local needs no key; the tunnel check reads the address and token only.
    r = fake_report(provider="Local", tunnel_url="wss://abc.trycloudflare.com", tunnel_token="a" * 40)
    assert r["selected"]["needs_key"] is False and r["mcp"]["issue"] is None


def test_microphone_permission_reflects_the_windows_privacy_setting():
    blocked = setup.microphone_permission("Deny", platform="win32")
    assert blocked["name"] == "Microphone" and blocked["status"] == "blocked"
    assert "Let desktop apps access your microphone" in blocked["note"]
    ok = setup.microphone_permission("Allow", platform="win32")
    assert ok["status"] == "ok" and "hold the talk key" in ok["note"]
    # Never set on Windows (None) allows desktop apps; macOS has its own prompt.
    assert setup.microphone_permission(None, platform="darwin")["status"] == "ok"
    row = setup.permissions()[2]
    assert row["name"] == "Microphone" and row["status"] != "not yet"


def test_cli_setup_json_and_plain(monkeypatch, capsys):
    monkeypatch.setattr(accounts, "detect", lambda *a, **k: dict(NO_AGENTS))
    monkeypatch.setattr(accounts, "cloudflared", lambda env=None, home=None: None)
    monkeypatch.setenv("FREEFALL_TUNNEL_TOKEN", "b" * 40)
    code = cli.main(
        [
            "setup",
            "--json",
            "--provider",
            "OpenAI",
            "--saved",
            "OPENAI_API_KEY",
            "--decider",
            "openai:gpt-6-luna",
            "--tunnel-url",
            "wss://abc.trycloudflare.com",
        ]
    )
    assert code == 0
    r = json.loads(capsys.readouterr().out)
    assert r["ok"] is True
    assert r["selected"]["spec"] == "openai:gpt-6-luna"
    assert r["selected"]["needs_key"] is False
    assert r["agents"] == NO_AGENTS
    assert r["disclosure"]["recipients"] == ["OpenAI"]
    assert r["mcp"]["issue"] is None
    assert [p["name"] for p in r["providers"]][0] == "OpenRouter"

    assert cli.main(["setup", "--provider", "Local"]) == 0
    out = capsys.readouterr().out
    assert "Model: Local (ollama:qwen2.5vl:7b)" in out
    assert "What is sent:" in out
    assert "on this PC only" in out
