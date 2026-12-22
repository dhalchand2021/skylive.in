import asyncio
import json
import wave
from io import BytesIO

import httpx
import pytest

from freefall import connection_test


@pytest.fixture
def run_probe(monkeypatch):
    monkeypatch.setenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", "https://vision.example/v1")
    monkeypatch.setenv("FREEFALL_REMOTE_STT_BASE_URL", "http://127.0.0.1:8178/speech/v1")
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "vision-token")
    monkeypatch.setenv("REMOTE_STT_API_KEY", "speech-token")

    def run(service, handler):
        async def test():
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as session:
                monkeypatch.setattr(connection_test, "client", lambda _: session)
                return await connection_test.probe(service, "model/test")

        return asyncio.run(test())

    return run


def test_llm_only(run_probe):
    def reply(request):
        assert str(request.url) == "https://vision.example/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer vision-token"
        payload = json.loads(request.content)
        assert payload["model"] == "model/test" and payload["stream"]
        assert payload["messages"] == [{"role": "user", "content": "1+1"}]
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"2"}}]}\n\ndata: [DONE]\n\n')

    assert run_probe("llm", reply).startswith("ok ")


def test_stt_only(run_probe):
    def reply(request):
        assert str(request.url) == "http://127.0.0.1:8178/speech/v1/audio/transcriptions"
        assert request.headers["authorization"] == "Bearer speech-token"
        assert b'name="model"\r\n\r\nmodel/test' in request.content
        with wave.open(BytesIO(request.content[request.content.index(b"RIFF") :])) as audio:
            assert audio.getframerate() == audio.getnframes() == 24000
            assert audio.readframes(24000) == bytes(48000)
        return httpx.Response(200, json={"text": ""})

    assert run_probe("stt", reply).startswith("ok ")


@pytest.mark.parametrize("service", ["llm", "stt"])
@pytest.mark.parametrize("code", [200, 307, 401, 404, 429, 503])
def test_keyless_and_safe_errors(monkeypatch, run_probe, service, code):
    monkeypatch.delenv("OPENAI_COMPATIBLE_API_KEY")
    monkeypatch.delenv("REMOTE_STT_API_KEY")

    def reply(request):
        assert "authorization" not in request.headers
        return httpx.Response(code, headers={"location": "https://elsewhere.example"}, json={"error": "secret"})

    assert run_probe(service, reply) == ("invalid" if code == 200 else f"http {code}")


def test_timeout(run_probe):
    def reply(request):
        raise httpx.ReadTimeout("secret")

    assert run_probe("llm", reply) == "timeout"


@pytest.mark.parametrize("service", ["llm", "stt"])
def test_missing_endpoint_never_uses_a_default(monkeypatch, run_probe, service):
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL")
    monkeypatch.delenv("FREEFALL_REMOTE_STT_BASE_URL")
    assert run_probe(service, lambda _: pytest.fail("unexpected request")) == "invalid"


def test_role_only_event_does_not_hide_a_stream_error(run_probe):
    def reply(request):
        return httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"role":"assistant"}}]}\n\ndata: {"error":"private details"}\n\n',
        )

    assert run_probe("llm", reply) == "invalid"


def test_cli_works_without_global_asyncio(monkeypatch, capsys):
    from freefall import cli

    async def probe(service, model):
        assert (service, model) == ("stt", "voice")
        return "ok 42"

    monkeypatch.delattr(cli, "asyncio", raising=False)
    monkeypatch.setattr(connection_test, "probe", probe)
    args = cli.build_parser().parse_args(["test-connection", "stt", "--model=voice"])
    args.func(args)
    assert capsys.readouterr().out == "ok 42\n"
