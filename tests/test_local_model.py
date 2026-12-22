"""Synthetic local server responses exercise the real CLI, HTTP and planner adapter."""

import asyncio
import base64
import json
import sys
from io import BytesIO, TextIOWrapper
from unittest.mock import Mock

import httpx
import pytest
from PIL import Image

from freefall import local_model
from freefall.cli import main
from freefall.config import load_config
from freefall.providers import get_provider


@pytest.fixture
def server(monkeypatch):
    seen = []
    client = httpx.Client
    async_client = httpx.AsyncClient
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "unused-in-test")
    for vendor in local_model.SERVERS:
        monkeypatch.delenv(f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL", raising=False)
    monkeypatch.setattr(local_model.secrets, "randbelow", lambda _: 3456)

    def install(handler):
        def respond(request):
            assert request.url.host in {"localhost", "127.0.0.1", "::1"}
            assert "authorization" not in request.headers
            seen.append(request)
            return handler(request)

        def factory(cls, **kwargs):
            assert kwargs["trust_env"] is False
            kwargs["transport"] = httpx.MockTransport(respond)
            return cls(**kwargs)

        monkeypatch.setattr(httpx, "Client", lambda **kw: factory(client, **kw))
        monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: factory(async_client, **kw))
        return seen

    return install


def stream(text):
    events = [json.dumps({"choices": [{"delta": {"content": part}}]}) for part in (text[:2], text[2:])]
    return httpx.Response(200, text="".join(f"data: {s}\n\n" for s in events) + "data: [DONE]\n\n")


def test_list_only_shows_usable_ids_in_server_order(server, capsys):
    rows = [{"id": x} for x in ["  foo:7b ", None, "", "foo:7b", "猫/小", "\033[2J"]] + [None, "x"]
    seen = server(lambda _: httpx.Response(200, json={"data": rows}))
    assert main(["local-model", "--list", "--json", "--server", "lmstudio"]) == 0
    assert json.loads(capsys.readouterr().out)["models"] == ["foo:7b", "猫/小"]
    assert [str(r.url) for r in seen] == ["http://localhost:1234/v1/models"]


def test_interactive_choice_checks_real_image_payload_and_exports_profile(server, tmp_path, monkeypatch, capsys):
    def handle(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "first"}, {"id": '本地/"x":7b'}]})
        body = json.loads(request.content)
        assert body["model"] == '本地/"x":7b'
        assert "think" not in body
        content = body["messages"][-1]["content"]
        if isinstance(content, list):
            assert "4456" not in content[1]["text"]
            jpeg = base64.b64decode(content[0]["image_url"]["url"].split(",")[1])
            with Image.open(BytesIO(jpeg)) as image:
                assert image.format == "JPEG"
                assert image.convert("L").getextrema() == (0, 255)
        else:
            assert "4456" in content
        return stream("4456")

    seen = server(handle)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "2")
    path = tmp_path / "model.toml"
    assert main(["local-model", "--url", "http://127.0.0.1:9876/api/v1/", "--save", str(path)]) == 0
    assert [r.url.path for r in seen] == ["/api/v1/models", "/api/v1/chat/completions", "/api/v1/chat/completions"]
    assert "vision: passed" in capsys.readouterr().out
    cfg = load_config(path)
    assert cfg.dry_run and cfg.decider == "local"
    assert cfg.provider == 'openai-compatible:本地/"x":7b'
    assert get_provider(cfg.provider, cfg).base_url == "http://127.0.0.1:9876/api/v1"
    assert "unused-in-test" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "response, reason",
    [
        (httpx.Response(400, text="private detail"), "request failed"),
        (stream("1234"), "mismatch"),
        (stream(""), "empty"),
    ],
)
def test_failed_image_check_does_not_save(server, tmp_path, capsys, response, reason):
    path = tmp_path / "profile.toml"
    seen = server(lambda req: response if len(seen) == 2 else stream("4456"))
    assert main(["local-model", "--model", "tiny", "--json", "--save", str(path)]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["text"]["status"] == "passed"
    assert data["vision"]["status"] == reason
    assert not data["passed"] and not path.exists()
    assert "private detail" not in str(data)
    assert len(seen) == 2 and all(r.method == "POST" for r in seen)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org",
        "http://localhost:12/v1?key=x",
        "http://user@localhost",
        "file:///tmp",
        "http://127.0.0.1:0",
        "http://localhost:65536",
        "http://localhost/v1?",
        "http://localhost/v1#",
    ],
)
def test_reject_nonlocal_or_ambiguous_urls_before_contact(server, url):
    seen = server(lambda _: pytest.fail("unexpected request"))
    assert main(["local-model", "--url", url, "--list"]) == 2
    assert not seen


def test_existing_profile_and_conflicting_endpoint_prevent_inference(server, monkeypatch, tmp_path):
    seen = server(lambda _: pytest.fail("unexpected request"))
    path = tmp_path / "local.toml"
    path.write_bytes(b"original")
    assert main(["local-model", "--model", "m", "--save", str(path)]) == 2
    assert path.read_bytes() == b"original"
    monkeypatch.setenv("FREEFALL_OLLAMA_BASE_URL", "https://example.org/v1")
    assert main(["local-model", "--model", "m"]) == 2
    assert not seen


@pytest.mark.parametrize("payload", [None, {"data": "wrong"}, {"data": None}])
def test_malformed_catalog_is_an_error(server, payload, capsys):
    server(lambda _: httpx.Response(200, content=json.dumps(payload)))
    assert main(["local-model", "--list"]) == 2
    assert "data list" in capsys.readouterr().err


@pytest.mark.parametrize("vendor", local_model.SERVERS)
def test_saved_profile_keeps_keyless_planner_after_reload(vendor, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_COMPATIBLE_API_KEY", "test-placeholder")
    monkeypatch.delenv(f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL", raising=False)
    cfg = local_model.planner(vendor, "http://127.0.0.1:1234/v1", "test:7b")
    path = tmp_path / "local.toml"
    path.write_text(local_model.profile(cfg), encoding="utf-8")
    restored = load_config(path)
    for selection in (cfg, restored):
        provider = get_provider(selection.provider, selection)
        assert "authorization" not in provider.headers()


def test_redirected_windows_listing_keeps_rows_after_unicode(server, monkeypatch):
    server(lambda _: httpx.Response(200, json={"data": [{"id": "模型"}, {"id": "next"}]}))
    buffer = BytesIO()
    output = TextIOWrapper(buffer, encoding="cp1252", write_through=True)
    monkeypatch.setattr(sys, "stdout", output)
    assert main(["local-model", "--list"]) == 0
    assert "ollama:next" in buffer.getvalue().decode("cp1252")


@pytest.mark.parametrize("suffix", ["/models", "/chat/completions/", ""])
def test_pasted_endpoints_keep_the_api_prefix(server, suffix):
    seen = server(lambda _: httpx.Response(200, json={"data": []}))
    assert main(["local-model", "--url", "http://localhost:8080/prefix/v1" + suffix, "--list"]) == 0
    assert seen[0].url.path == "/prefix/v1/models"


def test_discovery_failure_in_json_is_actionable(server, capsys):
    def unavailable(request):
        raise httpx.ConnectError("private detail", request=request)

    server(unavailable)
    assert main(["local-model", "--list", "--json"]) == 2
    error = json.loads(capsys.readouterr().out)
    assert error["passed"] is False
    assert "server" in error["error"] and "private detail" not in error["error"]


def test_selection_can_retry_invalid_choice_then_cancel(server, monkeypatch, tmp_path):
    seen = server(lambda _: httpx.Response(200, json={"data": [{"id": "model"}]}))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["9", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    target = tmp_path / "local.toml"
    assert main(["local-model", "--save", str(target)]) == 0
    assert len(seen) == 1 and not target.exists()


@pytest.mark.parametrize("catalog", [[], [{"id": "one"}]])
def test_interactive_manual_id_when_model_is_unlisted(server, monkeypatch, catalog):
    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": catalog})
        assert json.loads(request.content)["model"] == "manual:7b"
        return stream("4456")

    seen = server(respond)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["manual:7b", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert main(["local-model", "--url", "http://localhost:8099"]) == 0
    assert [r.method for r in seen] == ["GET", "POST", "POST"]


def test_stalled_text_request_does_not_start_another_wait(server, capsys):
    def timeout(request):
        raise httpx.ReadTimeout("stalled", request=request)

    seen = server(timeout)
    assert main(["local-model", "--model", "m", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["text"]["status"] == "timeout"
    assert report["vision"]["status"] == "skipped"
    assert len(seen) == 1


def test_connection_refusal_is_distinct_from_an_image_mismatch(server, capsys):
    def fail(request):
        raise httpx.ConnectError("connection refused", request=request)

    seen = server(fail)
    assert main(["local-model", "--model", "m", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["text"]["status"] == "unreachable"
    assert report["vision"]["status"] == "skipped"
    assert len(seen) == 1


def test_a_complete_answer_with_trailing_junk_is_not_a_pass(server, capsys):
    def invalid_response(request):
        chunks = ["4456" + " " * 520, "later text"]
        data = [json.dumps({"choices": [{"delta": {"content": part}}]}) for part in chunks]
        return httpx.Response(200, text="".join(f"data: {event}\n\n" for event in data))

    server(invalid_response)
    assert main(["local-model", "--model", "m", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["text"]["status"] == "mismatch"


def test_check_can_be_interrupted_without_creating_a_profile(server, monkeypatch, tmp_path, capsys):
    async def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(local_model, "check_pair", interrupt)
    target = tmp_path / "cancel.toml"
    assert main(["local-model", "--model", "m", "--json", "--save", str(target)]) == 130
    assert json.loads(capsys.readouterr().out)["error"] == "cancelled"
    assert not target.exists()


def test_server_without_listing_can_still_check_a_typed_id(server, monkeypatch):
    def respond(request):
        if request.method == "GET":
            return httpx.Response(404)
        assert json.loads(request.content)["model"] == "manual"
        return stream("4456")

    seen = server(respond)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "manual")
    assert main(["local-model", "--url", "http://localhost:8020/models"]) == 0
    assert [r.url.path for r in seen] == ["/v1/models", "/v1/chat/completions", "/v1/chat/completions"]


def test_model_index_takes_priority_over_numeric_ids(monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "2")
    assert local_model.select_model(["2", "chosen"]) == "chosen"


def test_interactive_recheck_preserves_selection_and_only_saves_success(server, monkeypatch, tmp_path):
    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "chosen"}]})
        if len(seen) == 2:
            raise httpx.ConnectError("model loading", request=request)
        assert json.loads(request.content)["model"] == "chosen"
        return stream("4456")

    seen = server(respond)
    target = tmp_path / "retried.toml"
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["1", "r"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert main(["local-model", "--save", str(target)]) == 0
    assert load_config(target).provider == "ollama:chosen"
    assert [r.method for r in seen] == ["GET", "POST", "POST", "POST"]


def test_declining_a_recheck_keeps_the_failed_exit_code(server, monkeypatch, tmp_path):
    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "m"}]})
        return stream("wrong")

    server(respond)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["1", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    target = tmp_path / "not-saved.toml"
    assert main(["local-model", "--save", str(target)]) == 1
    assert not target.exists()


def test_timeout_stops_a_stalled_stream(monkeypatch):
    async def stall(*args, **kwargs):
        await asyncio.Event().wait()
        yield ""

    monkeypatch.setattr(local_model, "get_provider", lambda *args: Mock(stream=stall))
    cfg = local_model.planner("vllm", "http://[::1]:8000", "tiny")
    assert asyncio.run(local_model.check(cfg, vision=False, timeout=0.01)).status == "timeout"
