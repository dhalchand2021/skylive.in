import asyncio
import json
from unittest.mock import patch
import httpx
import pytest
from freefall.providers.base import EmptyResponsesText, ProviderError
from freefall.providers.openai_responses import OpenAIResponses
from test_model_blip_retry import run, _clicks

cmd = "click 100 200\n"
obj = {
    "status": "completed",
    "output": [{"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": cmd}]}],
}
end = {"type": "response.completed", "response": obj}
delta = {"type": "response.output_text.delta", "delta": cmd}
done = {"type": "response.output_text.done", "text": cmd}


def parse(*events, raw=None):
    async def read():
        body = "".join("data: " + (e if isinstance(e, str) else json.dumps(e)) + "\n\n" for e in events)

        def reply(request):
            assert json.loads(request.content)["max_output_tokens"] == 2048
            return httpx.Response(200, json=raw) if raw else httpx.Response(200, text=body)

        client = httpx.AsyncClient(transport=httpx.MockTransport(reply))
        with patch("httpx.AsyncClient", return_value=client):
            return "".join([s async for s in OpenAIResponses(api_key="test").stream([], max_tokens=2048)])

    return asyncio.run(read())


def test_cases():
    assert parse(delta, done, end) == parse(end) == parse(done, "[DONE]") == parse(raw=obj) == cmd
    with pytest.raises(EmptyResponsesText):
        parse("[DONE]")
    with pytest.raises(ProviderError):
        parse(done, {"type": "response.incomplete"})
    with pytest.raises(ProviderError):
        parse(done)
    with pytest.raises(ProviderError):
        parse(raw=dict(obj, status="incomplete"))


def test_retry():
    empty = EmptyResponsesText("the planner returned no text")
    _, provider, backend, waits = run(empty, cmd, max_turns=1)
    assert len(provider.calls) == 2 and len(waits) == 1 and _clicks(backend) == 1
    _, provider, backend, waits = run(empty, empty, cmd, max_turns=1)
    assert len(provider.calls) == 2 and len(waits) == 1 and _clicks(backend) == 0


def test_partial_or_refusal():
    with pytest.raises(ProviderError, match="max_output_tokens=2048"):
        parse(
            done, {"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}}
        )
    with pytest.raises(ProviderError):
        parse(done, {"type": "response.refusal.done"})
    with pytest.raises(ProviderError):
        parse(done, done, "[DONE]")
    with pytest.raises(ProviderError):
        parse(raw={"status": "completed", "output": [{"type": "function_call", "arguments": cmd}]})


def test_no_replay_after_dispatch():
    empty = EmptyResponsesText("the planner returned no text")
    _, provider, backend, waits = run([cmd, empty], cmd, max_turns=1)
    assert len(provider.calls) == 1 and not waits and _clicks(backend) <= 1


def test_gateway_placeholder_messages():
    blank = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": ""}]}
    items = [{"type": "reasoning"}, blank] * 5
    empty = dict(obj, output=items)
    with pytest.raises(EmptyResponsesText):
        parse(dict(end, response=empty))
    good = dict(end, response=dict(obj, output=items + obj["output"] + [blank]))
    assert parse(good) == cmd
    assert parse(delta, good) == cmd
    assert parse(done, dict(done, text=""), good) == cmd
    with pytest.raises(EmptyResponsesText):
        parse(dict(end, response=dict(obj, output=obj["output"] * 2)))


def test_empty_plan_full_loop(monkeypatch):
    from test_brain import make

    brain, _, backend, _ = make("", verify_done=False, max_turns=1)
    brain.provider = OpenAIResponses(api_key="test")
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        msg = {"type": "message", "content": [{"type": "output_text", "text": ""}]}
        output = [msg] * 5
        if len(calls) == 2:
            output.append(dict(msg, content=[{"type": "output_text", "text": 'done "ready"'}]))
        event = dict(end, response=dict(obj, output=output))
        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(handler)))
    result = asyncio.run(brain.run("read the label"))
    assert result.status == "done" and len(calls) == 2 and not backend.posted
    assert "No usable command" in str(calls[1])


def structured_read(events):
    from freefall.brain.prompt import system_prompt
    from freefall.types import Message

    async def read():
        def handler(request):
            data = json.loads(request.content)
            assert data["text"]["format"]["strict"] and data["stream"]
            return httpx.Response(200, text="".join("data: " + json.dumps(e) + "\n\n" for e in events))

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        model = OpenAIResponses("gpt-6-luna", api_key="test", base_url="https://api.rdcore.asia/v1")
        with patch("httpx.AsyncClient", return_value=client):
            return [
                v
                async for v in model.stream(
                    [Message("system", system_prompt(app_client=True)), Message("user", "test")]
                )
            ]

    return asyncio.run(read())


def test_structured_delivery():
    body = json.dumps({"commands": cmd})
    blank = {"type": "message", "content": [{"type": "output_text", "text": ""}]}
    text = {"type": "message", "content": [{"type": "output_text", "text": body}]}
    final = dict(end, response=dict(obj, output=[blank] * 5 + [text]))
    assert structured_read([dict(delta, delta=body[:8]), dict(delta, delta=body[8:]), final]) == [cmd]
    assert structured_read([final]) == [cmd]
    with pytest.raises(EmptyResponsesText):
        structured_read([dict(delta, delta=json.dumps({"commands": "press return"})), final])
    with pytest.raises(EmptyResponsesText):
        structured_read([dict(end, response=dict(obj, output=[blank] * 5))])
    with pytest.raises(ProviderError):
        structured_read([dict(delta, delta=body), {"type": "response.incomplete"}])
    with pytest.raises(EmptyResponsesText):
        structured_read([end])
