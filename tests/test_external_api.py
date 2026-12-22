"""Offline tests for importing a credential-free Chat Completions endpoint."""

import json
from io import StringIO

import httpx
import pytest

from freefall import cli
from freefall.external_api import PROBE, ApiSpec
from freefall.providers import _http


@pytest.mark.parametrize(
    "fields",
    [
        {"api_key": "private-fixture"},
        {"type": "other"},
        {"base_url": "http://example.test/v1"},
        {"base_url": "https://user:private-fixture@example.org/v1"},
        {"base_url": "https://example.test/v1?key=private-fixture"},
        {"base_url": "https://example.test/v1#private-fixture"},
        {"base_url": "https://example.test:99999/v1"},
        {"model": ""},
        {"model": ["wrong"]},
    ],
)
def test_profile_rejects_invalid_input_without_echoing_it(fields):
    with pytest.raises(ValueError) as exc:
        ApiSpec.parse({"base_url": "https://example.test/v1", "model": "m", **fields})
    assert "private-fixture" not in str(exc.value)


@pytest.mark.parametrize("failure", [False, True])
def test_import_from_chat_entry_point(tmp_path, monkeypatch, capsys, failure):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("FREEFALL_OPENAI_COMPATIBLE_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "unrelated")
    profile = tmp_path / "gateway.json"
    spec = {"base_url": "https://example.test/v1/chat/completions", "model": "org/test:v2"}
    profile.write_text(json.dumps(spec), encoding="utf-8-sig")
    sent = []

    def handler(request):
        assert str(request.url) == "https://example.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer private-fixture"
        body = json.loads(request.content)
        assert body["model"] == "org/test:v2"
        sent.append([m["content"] for m in body["messages"]])
        if failure:
            return httpx.Response(401, text="private-fixture")
        data = {"choices": [{"delta": {"content": "result"}, "finish_reason": "stop"}]}
        return httpx.Response(200, text="data: " + json.dumps(data) + "\n\n")

    monkeypatch.setattr("freefall.external_api.getpass", lambda _: "private-fixture")
    monkeypatch.setattr("sys.stdin", StringIO("first\nsecond\n/exit\n"))
    monkeypatch.setattr(_http, "client", lambda *args: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    code = cli.main(["chat", "--api-profile", str(profile)])
    output = capsys.readouterr()
    assert "private-fixture" not in output.out + output.err
    assert sent == ([[PROBE]] if failure else [[PROBE], ["first"], ["first", "result", "second"]])
    assert code == (2 if failure else 0)
