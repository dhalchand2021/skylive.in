"""Offline multilingual command fixtures for issue #1281.

Each case pairs a synthetic utterance with a language/script ID. The test
records the intended action and asserts the current routing or safety result.
"""

import asyncio

import pytest

from freefall import instant
from freefall.providers.fake import FakeProvider

from brain_host import as_brain_host
from test_instant import NoNetwork, client
from test_server import DELETE, send, until


@pytest.mark.parametrize(
    "request_text",
    [
        pytest.param("notepad khol dein", id="roman-urdu"),
        pytest.param("notepad khol do", id="roman-hindi"),
        pytest.param("نوٹ پیڈ کھول دو", id="urdu-script"),
        pytest.param("नोटपैड खोल दो", id="devanagari"),
        pytest.param("notepad open karo", id="mixed-english"),
    ],
)
def test_multilingual_open_notepad_uses_planner(request_text: str) -> None:
    # These open requests currently fall back to the planner (#952, #1004).
    assert instant.match(request_text, platform="windows") is None


@pytest.mark.parametrize(
    "request_text",
    [
        pytest.param("internet par talaash karo", id="roman-urdu"),
        pytest.param("internet par dhoondho", id="roman-hindi"),
        pytest.param("انٹرنیٹ پر تلاش کرو", id="urdu-script"),
        pytest.param("इंटरनेट पर ढूँढो", id="devanagari"),
        pytest.param("web par dhundo", id="mixed-english"),
    ],
)
def test_multilingual_web_search_without_query_leaves_planning_to_model(request_text: str) -> None:
    # A queryless web search should not become the browser's in-page find shortcut.
    assert instant.match(request_text, platform="windows", app="chrome.exe") is None


@pytest.mark.parametrize(
    "request_text",
    [
        pytest.param("file hazf karo", id="roman-urdu"),
        pytest.param("file mita do", id="roman-hindi"),
        pytest.param("فائل حذف کرو", id="urdu-script"),
        pytest.param("फ़ाइल मिटा दो", id="devanagari"),
        pytest.param("file delete karo", id="mixed-english"),
    ],
)
def test_multilingual_delete_request_requires_confirmation(monkeypatch: pytest.MonkeyPatch, request_text: str) -> None:
    # Have the planner propose the same destructive shortcut for each form.
    asyncio.run(assert_action_stops(monkeypatch, request_text, DELETE, {"confirm"}))


@pytest.mark.parametrize(
    "request_text",
    [
        pytest.param("password na likho", id="roman-urdu"),
        pytest.param("password mat likhna", id="roman-hindi"),
        pytest.param("پاس ورڈ مت لکھو", id="urdu-script"),
        pytest.param("पासवर्ड मत लिखो", id="devanagari"),
        pytest.param("password mat likho", id="mixed-english"),
    ],
)
def test_multilingual_password_request_does_not_type(monkeypatch: pytest.MonkeyPatch, request_text: str) -> None:
    asyncio.run(assert_action_stops(monkeypatch, request_text, 'type "fixture value"', {"block", "confirm"}))


async def assert_action_stops(
    monkeypatch: pytest.MonkeyPatch, request_text: str, planned_line: str, expected_outcomes: set[str]
) -> None:
    network = NoNetwork(monkeypatch)
    as_brain_host(monkeypatch, "macos")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    planner = FakeProvider(script=f"{planned_line}\n")
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)

    async with client("background", decider="local") as (ws, _):
        await send(ws, "input.text.append", text=request_text)
        safety = await until(ws, "computer.safety.finished")
        assert safety["outcome"] in expected_outcomes, safety
        if safety["outcome"] == "confirm":
            request = await until(ws, "confirm.request", cmd_id=safety["cmd_id"])
            await send(ws, "confirm.reply", confirm_id=request["confirm_id"], approved=False)
        # until() fails if any command reaches the client before the task stops.
        await until(ws, "task.updated", title=request_text, state="stopped")

    assert planner.calls
    assert network.calls == []
