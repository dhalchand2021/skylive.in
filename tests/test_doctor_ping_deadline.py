"""Doctor deadlines with real HTTP adapters and offline SSE peers."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from freefall import cli, providers
from freefall.config import Config
from freefall.providers import _http


class Reply(httpx.AsyncByteStream):
    def __init__(self, model, first_text):
        self.model = model
        self.first_text = first_text
        self.finished = False
        self.closed = False
        self.beats = 0

    async def __aiter__(self):
        if self.model == "ready" or self.first_text:
            yield b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
        if self.model == "stalled":
            # Finite so the unfixed implementation also leaves no pending work.
            for _ in range(40):
                self.beats += 1
                yield b": keepalive\n\n"
                await asyncio.sleep(0.005)
        self.finished = True
        yield b"data: [DONE]\n\n"

    async def aclose(self):
        self.closed = True


@pytest.fixture
def doctor(monkeypatch, capsys, tmp_path):
    cfg = Config(
        provider="gemini:fixture",
        decider="local",
        key_envs={"gemini": ["FREEFALL_TEST_PING_KEY"]},
        data_dir=str(tmp_path / "doctor-data"),
    )
    monkeypatch.setenv("FREEFALL_TEST_PING_KEY", "fixture")
    monkeypatch.setattr(cli, "_config_from_args", lambda args: cfg)
    monkeypatch.setattr(cli, "_perm_checks", lambda: [])
    monkeypatch.setattr(cli, "_local_servers", AsyncMock(return_value=[]))
    monkeypatch.setattr(cli, "_port_open", lambda *args: True)
    monkeypatch.setattr(cli, "app_selection", lambda: (None, None))
    monkeypatch.setattr(cli, "agent_accounts_check", lambda: [])
    monkeypatch.setattr(cli, "_host_app", lambda: "fixture terminal")
    monkeypatch.setattr(cli, "DOCTOR_PING_TIMEOUT_S", 0.03, raising=False)
    for check in ("pointer_check", "voice_check", "chatgpt_plan_check"):
        monkeypatch.setattr(cli, check, lambda cfg: ("ok", None))

    from freefall.capture import displays

    monkeypatch.setattr(displays, "list_displays", lambda: [])
    monkeypatch.setattr(displays, "cursor_position", lambda: (0, 0))
    calls, replies, clients = [], [], []

    def run(*args, first_text=False):
        def handle(request):
            payload = json.loads(request.content)
            model = payload["model"]
            calls.append(model)
            assert payload["max_tokens"] == 20
            assert payload["messages"] == [{"role": "user", "content": "Reply with the single word: ok"}]
            if model == "error":
                return httpx.Response(503, json={"error": {"message": "fixture outage"}})
            reply = Reply(model, first_text and model == "stalled")
            replies.append(reply)
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=reply)

        def client(*args):
            value = httpx.AsyncClient(transport=httpx.MockTransport(handle), timeout=_http.DEFAULT_TIMEOUT)
            clients.append(value)
            return value

        monkeypatch.setattr(_http, "client", client)
        assert cli.main(["doctor", *args]) == 0
        return capsys.readouterr().out

    yield SimpleNamespace(run=run, calls=calls, replies=replies)

    async def close():
        for client in clients:
            await client.aclose()

    asyncio.run(close())


@pytest.mark.parametrize("first_text", [False, True])
def test_heartbeat_deadline_closes_response_and_continues_to_next_model(doctor, first_text):
    output = doctor.run(
        "--ping",
        "--ping-spec",
        "openai-compatible:stalled",
        "--ping-spec",
        "openai-compatible:ready",
        first_text=first_text,
    )
    assert doctor.calls == ["stalled", "ready"]
    stalled, ready = doctor.replies
    assert stalled.beats and stalled.closed and not stalled.finished
    assert ready.closed
    assert "FAIL ping timed out" in output
    assert "To fix" in output and "All good" not in output
    assert "openai-compatible:ready" in output


@pytest.mark.parametrize("model, expected", [("empty", "no text returned"), ("error", "HTTP 503")])
def test_existing_provider_failures_are_not_relabelled_as_deadlines(doctor, model, expected):
    output = doctor.run("--ping", "--ping-spec", f"openai-compatible:{model}")
    assert doctor.calls == [model]
    assert expected in output and "FAIL" in output
    assert "ping timed out" not in output and "All good" not in output


def test_completed_ping_is_still_successful(doctor):
    output = doctor.run("--ping", "--ping-spec", "openai-compatible:ready")
    assert doctor.calls == ["ready"] and doctor.replies[0].closed
    assert "All good" in output and "ping timed out" not in output


def test_plain_doctor_still_sends_no_ping(doctor):
    doctor.run()
    assert doctor.calls == []


def test_shared_benchmark_ping_is_not_limited_by_doctor_deadline(monkeypatch):
    async def stream(*args, **kwargs):
        await asyncio.sleep(0.02)
        yield "ok"

    monkeypatch.setattr(cli, "DOCTOR_PING_TIMEOUT_S", 0.001, raising=False)
    monkeypatch.setattr(providers, "get_provider", lambda *_: SimpleNamespace(stream=stream))
    ok, message = asyncio.run(cli._ping("fake", Config()))
    assert ok and "reply 'ok'" in message


def test_doctor_ping_preserves_caller_cancellation(monkeypatch):
    async def run():
        entered = asyncio.Event()
        cleaned = asyncio.Event()

        async def ping(*args):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        monkeypatch.setattr(cli, "_ping", ping)
        task = asyncio.create_task(cli._doctor_ping("fake", Config()))
        try:
            async with asyncio.timeout(1):
                await entered.wait()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            assert task.cancelled() and cleaned.is_set()
        finally:
            task.cancel()
            async with asyncio.timeout(1):
                await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())
