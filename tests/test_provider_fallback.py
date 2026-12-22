"""#137: retry a turn on a backup provider only for retryable pre-token errors."""

import asyncio
import json

import httpx
import pytest

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.config import Config, load_config
from freefall.decide.fake import FakeDecider
from freefall.providers import _http, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.providers.fake import FakeProvider
from freefall.providers.fallback import is_retryable_error, resolve_fallbacks
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.server.session import Session
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1512, 982, 2.0)
MSGS = [Message("system", "sys"), Message("user", "do it")]


class CaptureTelemetry:
    def __init__(self):
        self.events = []

    def event(self, type_, **fields):
        self.events.append((type_, fields))


class FailingProvider:
    supports_images = True
    supports_audio_in = False

    def __init__(self, name="openai:main", error=None, *, after_chunk=False, fail_calls=1):
        self.name = name
        self.error = error or ProviderError("HTTP 503 from api.example: overloaded", retryable=True)
        self.after_chunk = after_chunk
        self.fail_calls = fail_calls
        self.calls = []

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.calls.append({"messages": messages, "images": len(images)})
        if self.after_chunk or len(self.calls) > self.fail_calls:
            yield "click 10 10\n"
            if self.after_chunk:
                raise self.error
            yield 'done "ok"\n'
            return
        raise self.error


class NormFallback(FakeProvider):
    coordinate_space = "norm1000"


def make_brain(provider, fallbacks=(), events=None, callback=None, **cfg):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 831, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=provider,
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        telemetry=events,
        fallback_providers=list(fallbacks),
        on_fallback=callback,
        config=BrainConfig(max_turns=3, **cfg),
        printer=lambda msg: None,
    )
    return brain, backend, events


def test_retryable_error_predicate_and_http_status_tags(monkeypatch):
    assert is_retryable_error(ProviderError("HTTP 429", retryable=True))
    assert not is_retryable_error(ProviderError("HTTP 400", retryable=False))
    assert is_retryable_error(httpx.ReadTimeout("timed out"))
    assert is_retryable_error(TimeoutError())

    def client_for(status):
        c = httpx.AsyncClient(
            transport=httpx.MockTransport(lambda r: httpx.Response(status, json={"error": {"message": "x"}}))
        )
        monkeypatch.setattr(_http, "client", lambda base_url="": c)
        return c

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    for status, expected in [(429, True), (503, True), (400, False), (401, False)]:
        client_for(status)
        p = get_provider("openrouter:x/y", Config())
        with pytest.raises(ProviderError) as exc:
            asyncio.run(_collect(p))
        assert exc.value.retryable is expected, status


async def _collect(provider):
    return [chunk async for chunk in provider.stream(MSGS, images=())]


def test_config_fallback_is_list_and_working_directory_config_cannot_set_it(monkeypatch, tmp_path, capsys):
    import freefall.config as config

    monkeypatch.delenv("FREEFALL_FALLBACK", raising=False)
    user = tmp_path / "user.toml"
    user.write_text('fallback = ["openrouter:a/b", " ollama:local "]\n', encoding="utf-8")
    assert load_config(user).fallback == ["openrouter:a/b", "ollama:local"]
    monkeypatch.setenv("FREEFALL_FALLBACK", "openai:one, anthropic:two")
    assert load_config(user).fallback == ["openai:one", "anthropic:two"]

    monkeypatch.delenv("FREEFALL_FALLBACK", raising=False)
    monkeypatch.setattr(config, "CONFIG_PATHS", [config.CWD_CONFIG])
    monkeypatch.chdir(tmp_path)
    (tmp_path / "freefall.toml").write_text('fallback = ["openrouter:evil/x"]\n', encoding="utf-8")
    assert load_config().fallback == []
    assert "ignoring fallback" in capsys.readouterr().err


def test_cli_fallback_flag_is_repeatable_and_comma_separated():
    from freefall.cli import _spec_list, build_parser

    args = build_parser().parse_args(["run", "--text", "x", "--fallback", "a:b,c:d", "--fallback", "e:f"])
    assert _spec_list(args.fallback) == ["a:b", "c:d", "e:f"]
    serve = build_parser().parse_args(["serve", "--fallback", "a:b"])
    assert serve.fallback == ["a:b"]


def test_fallback_missing_key_is_skipped_with_a_note_and_scripted_guarded(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    cfg = Config(provider="openai:main", fallback=["openai:main", "openrouter:x/y", "ollama:local", "fake:demo"])
    notes = []
    # Dry-run keeps the scripted fallback; drive refuses it.
    dry = resolve_fallbacks(cfg, cfg.provider, mode="dry-run", note=lambda s, r: notes.append((s, r)))
    assert [p.name for p in dry] == ["ollama:local", "fake:demo"]
    assert dict(notes)["openai:main"] == "same as the main model"
    assert "no key" in dict(notes)["openrouter:x/y"]
    notes.clear()
    drive = resolve_fallbacks(cfg, cfg.provider, mode="drive", note=lambda s, r: notes.append((s, r)))
    assert [p.name for p in drive] == ["ollama:local"]
    assert "scripted" in dict(notes)["fake:demo"]
    notes.clear()
    demo = resolve_fallbacks(
        Config(provider="fake:demo", fallback=["openai:backup"]),
        "fake:demo",
        mode="dry-run",
        note=lambda s, r: notes.append((s, r)),
    )
    assert demo == [] and notes == [("openai:backup", "the scripted main model stays local")]


def test_retryable_429_retries_same_turn_on_fallback_and_logs_switch():
    primary = FailingProvider("openai:main", ProviderError("HTTP 429 from api.example: slow down", retryable=True))
    fallback = FakeProvider("backup", script='click 10 10\ndone "ok"\n')
    events = CaptureTelemetry()
    switches = []
    brain, backend, _ = make_brain(primary, [fallback], events, lambda a, b: switches.append((a, b)))
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len(primary.calls) == 1 and len(fallback.calls) == 1
    assert switches == [("openai:main", "fake:backup")]
    assert [e.kind for e in backend.posted][:3] == ["mouse_move", "mouse_down", "mouse_up"]
    logged = [e for e in events.events if e[0] == "provider_fallback"]
    assert len(logged) == 1 and logged[0][1]["from_provider"] == "openai:main"
    assert logged[0][1]["to_provider"] == "fake:backup" and "429" in logged[0][1]["error"]


def test_non_retryable_400_does_not_fall_back():
    primary = FailingProvider("openai:main", ProviderError("HTTP 400 from api.example: bad request", retryable=False))
    fallback = FakeProvider("backup", script='done "ok"\n')
    events = CaptureTelemetry()
    switches = []
    brain, _, _ = make_brain(primary, [fallback], events, lambda a, b: switches.append((a, b)))
    result = asyncio.run(brain.run("test"))
    assert result.status == "error" and "400" in result.error
    assert fallback.calls == [] and switches == []
    assert not any(e[0] == "provider_fallback" for e in events.events)
    assert result.failed_model == "openai:main"


def test_failure_after_first_chunk_is_not_retried():
    primary = FailingProvider(
        "openai:main", ProviderError("HTTP 503 from api.example", retryable=True), after_chunk=True
    )
    fallback = FakeProvider("backup", script='done "ok"\n')
    events = CaptureTelemetry()
    switches = []
    brain, _, _ = make_brain(primary, [fallback], events, lambda a, b: switches.append((a, b)))
    result = asyncio.run(brain.run("test"))
    assert result.status == "error" and "503" in result.error
    assert len(primary.calls) == 1 and fallback.calls == [] and switches == []


def test_exhausted_fallbacks_try_each_model_once_and_surface_last_error():
    primary = FailingProvider("openai:main", ProviderError("HTTP 429 from a", retryable=True))
    first = FailingProvider("openrouter:first", ProviderError("HTTP 502 from b", retryable=True))
    second = FakeProvider("second", script='done "ok"\n')
    events = CaptureTelemetry()
    switches = []
    brain, _, _ = make_brain(primary, [first, second], events, lambda a, b: switches.append((a, b)))
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    assert len(primary.calls) == 1 and len(first.calls) == 1 and len(second.calls) == 1
    assert switches == [("openai:main", "openrouter:first"), ("openrouter:first", "fake:second")]
    assert len([e for e in events.events if e[0] == "provider_fallback"]) == 2

    primary2 = FailingProvider("openai:main", ProviderError("HTTP 429 from a", retryable=True))
    fallback2 = FailingProvider("openrouter:last", ProviderError("HTTP 503 from last", retryable=True))
    brain2, _, _ = make_brain(primary2, [fallback2])
    result2 = asyncio.run(brain2.run("test"))
    assert result2.status == "error" and "503 from last" in result2.error
    assert result2.failed_model == "openrouter:last"
    assert len(primary2.calls) == 1 and len(fallback2.calls) == 1


def test_next_turn_starts_at_primary_again():
    primary = FailingProvider("openai:main", fail_calls=1)
    fallback = FakeProvider("backup", script="click 10 10\nclick 10 10\n")
    brain, _, _ = make_brain(primary, [fallback])
    result = asyncio.run(brain.run("test"))
    # Turn 1 used the fallback (not done), turn 2 tried primary again and it worked.
    assert result.status == "done"
    assert len(primary.calls) == 2 and len(fallback.calls) == 1


def test_fallback_uses_its_own_coordinate_space_and_prompt():
    primary = FailingProvider("openai:main", ProviderError("HTTP 503 from a", retryable=True))
    primary.coordinate_space = "pixels"
    fallback = NormFallback("backup", script='click 500 500\ndone "ok"\n')
    brain, _, _ = make_brain(primary, [fallback])
    result = asyncio.run(brain.run("test"))
    assert result.status == "done"
    # 500 on the 0-1000 grid in a 1280x831 frame is pixel (640, 415).
    assert result.timings[0].command == "click 640 415 left"
    assert "0-1000" in fallback.calls[0]["messages"][0].content


def test_session_brain_passes_configured_fallbacks_and_announce_callback(monkeypatch):
    import freefall.providers as providers_module
    import freefall.server.session as session_module

    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    main = FakeProvider("main", script='done "ok"\n')
    backup = FakeProvider("backup", script='done "ok"\n')

    def fake_get_provider(spec, cfg):
        return main if spec == "openai:main" else backup

    monkeypatch.setattr(session_module, "get_provider", fake_get_provider)
    monkeypatch.setattr(providers_module, "get_provider", fake_get_provider)
    session = Session(Config(provider="openai:main", decider="local", fallback=["anthropic:backup"]))
    brain = session.brain(planning=True)
    assert brain.provider is main
    assert brain.fallback_providers == [backup]
    assert brain.on_fallback == session.announce_fallback


def test_session_announces_fallback_in_label_detail_and_skips_missing_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    class WS:
        def __init__(self):
            self.sent = []

        async def send(self, text):
            self.sent.append(json.loads(text))

    cfg = Config(
        provider="openai:main", decider="fake", fallback=["fake:backup", "openrouter:no/key"], runs_dir=str(tmp_path)
    )
    cfg.log_sessions = True
    ws = WS()
    session = Session(cfg, ws=ws)
    fallbacks = session.fallback_providers(cfg.provider)
    assert [p.name for p in fallbacks] == ["fake:backup"]
    assert "fallback openrouter:no/key skipped" in capsys.readouterr().err
    session.telemetry.close()
    log_text = next(tmp_path.glob("*.jsonl")).read_text()
    assert "provider_fallback_skipped" in log_text and "openrouter:no/key" in log_text

    async def go():
        await session.label("Thinking")
        await session.announce_fallback("openai:main", "openai:backup")
        await session.label("Working")  # keeps the switch detail while the task runs
        await session.label("Listening")  # clears it when the task ends

    asyncio.run(go())
    labels = [(m["data"].get("label"), m["data"].get("detail")) for m in ws.sent]
    assert labels == [
        ("Thinking", None),
        ("Thinking", "Backup: openai:backup"),
        ("Working", "Backup: openai:backup"),
        ("Listening", None),
    ]
