import asyncio
import json
from unittest.mock import patch

import httpx

from freefall.providers.base import Message
from freefall.providers.openai_responses import OpenAIResponses


def test_responses_preserves_a_line_separator_after_a_keepalive():
    expected = ["早晨，", "晴\u2028多云", "，傍晚。"]

    def delta(text):
        event = {"type": "response.output_text.delta", "delta": text}
        return f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode()

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield delta(expected[0])
            yield b"data:\n\n"
            # Split the UTF-8 bytes of U+2028 across HTTP chunks within one SSE data field.
            middle = delta(expected[1])
            cut = middle.index("\u2028".encode()) + 1
            yield middle[:cut]
            yield middle[cut:]
            yield delta(expected[2])
            yield b'data: {"type":"response.completed","response":{"status":"completed"}}\n\n'

    def handle(request):
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=Stream())

    provider = OpenAIResponses(api_key="test", base_url="https://example.invalid")

    async def collect():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handle), trust_env=False)
        with patch.object(httpx, "AsyncClient", return_value=client):
            return [part async for part in provider.stream([Message("user", "天气")])]

    assert asyncio.run(collect()) == expected
    assert provider.timing.done_at is not None
