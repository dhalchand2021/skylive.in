"""Offline multi-turn chat through the CLI and the provider interface."""

import asyncio
import json
from io import StringIO

import httpx
import pytest

from freefall import cli
from freefall.conversation import Conversation
from freefall.providers import Message, ProviderError
from freefall.providers.fake import FakeProvider


def test_history_keeps_complete_pairs_and_always_sends_the_current_request():
    history = Conversation(max_turns=2, max_chars=10)
    history.append("a", "01")
    history.append("b", "23")
    history.append("c", "45")
    assert history.messages("继续") == [
        Message("user", "b"),
        Message("assistant", "23"),
        Message("user", "c"),
        Message("assistant", "45"),
        Message("user", "继续"),
    ]
    history.append("long", "reply")
    assert history.messages("now") == [Message("user", "long"), Message("assistant", "reply"), Message("user", "now")]
    history.append("too long", "to retain")
    assert history.messages("x" * 100) == [Message("user", "x" * 100)]


def test_undo_and_clear_do_not_mutate_an_earlier_request():
    history = Conversation()
    history.append("one", "first")
    request = history.messages("two")
    history.append("two", "second")
    assert history.undo()
    assert history.messages("two") == request
    history.clear()
    assert not history.undo()
    assert history.messages("three") == [Message("user", "three")]
    assert len(request) == 3


def test_cli_follow_ups_are_role_separated_and_commands_stay_local(monkeypatch, tmp_path, capsys):
    provider = FakeProvider(script=["青松", "青松", "rewrite", "fresh"], chunk=1)
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: provider)
    monkeypatch.setattr("sys.stdin", StringIO("代号？\n再说一次\n/history\n/undo\n重写\n/clear\n你好\n/exit\n"))
    config = tmp_path / "test.toml"
    config.write_text('provider = "fake:demo"\n', encoding="utf-8")
    assert cli.main(["chat", "--config", str(config)]) == 0
    calls = provider.calls
    assert len(calls) == 4
    assert all(call["images"] == 0 for call in calls)
    assert calls[1]["messages"] == [
        Message("user", "代号？"),
        Message("assistant", "青松"),
        Message("user", "再说一次"),
    ]
    assert calls[2]["messages"] == calls[1]["messages"][:2] + [Message("user", "重写")]
    assert calls[3]["messages"] == [Message("user", "你好")]
    assert "代号？" in capsys.readouterr().out


def test_failed_empty_and_interrupted_turns_are_not_sent_back(monkeypatch, tmp_path):
    class Interrupted(FakeProvider):
        async def stream(self, messages, **kwargs):
            self.calls.append(messages)
            if len(self.calls) == 1:
                yield "partial"
                raise ProviderError("stream interrupted")
            if len(self.calls) == 2:
                yield "  "
                return
            if len(self.calls) == 3:
                self.timing.truncated = True
                yield "cut off"
                return
            self.timing.truncated = False
            yield "ok"

    provider = Interrupted()
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: provider)
    monkeypatch.setattr("sys.stdin", StringIO("first\nempty\ntruncated\nlast\n/exit\n"))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["chat", "--provider", "fake:demo"]) == 1
    assert provider.calls[-1] == [Message("user", "last")]


@pytest.mark.parametrize(
    ("reason", "done", "keep"),
    [
        (None, False, False),  # Clean EOF after a fragment.
        ("content_filter", True, False),
        ("length", True, False),
        ("stop", False, True),
        (None, True, True),  # Some compatible servers send only [DONE].
    ],
)
def test_chat_retains_only_complete_streams(monkeypatch, tmp_path, capsys, reason, done, keep):
    from freefall.providers import _http

    requests = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        requests.append([m["content"] for m in messages])
        middle = len(requests) == 2
        answer = ["first", "fragment", "last"][len(requests) - 1]
        choice = {"delta": {"content": answer}, "finish_reason": reason if middle else "stop"}
        body = "data: " + json.dumps({"choices": [choice]}) + "\n\n"
        if done or not middle:
            body += "data: [DONE]\n\n"
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(_http, "client", lambda base_url="": client)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.stdin", StringIO("one\ntwo\n/history\nthree\n/exit\n"))
    try:
        status = cli.main(["chat", "--provider", "ollama:demo"])
    finally:
        asyncio.run(client.aclose())
    output = capsys.readouterr()
    assert requests[1] == ["one", "first", "two"]
    expected = ["one", "first"] + (["two", "fragment"] if keep else [])
    assert requests[2] == [*expected, "three"]
    assert "You: one\nAssistant: first" in output.out
    assert ("You: two" in output.out) == keep
    assert ("Assistant: fragment" in output.out) == keep
    assert output.out.count("fragment") == (2 if keep else 1)
    assert status == (0 if keep else 1)


def test_repeated_stream_chunks_are_kept_once():
    from freefall.chat import reply

    provider = FakeProvider(script=["a longer response\n"], chunk=2, unreliable_seed=2, restart_after=2)
    history = Conversation()
    parts = []
    asyncio.run(reply(provider, history, "hi", parts.append))
    assert "".join(parts) == "a longer response\n"
    assert history.messages("next")[1] == Message("assistant", "a longer response\n")


@pytest.mark.parametrize("spec", ["codex:", "chatgpt:", "gemini-live:m", "gemini-computer-use:m", "realtime:m"])
def test_chat_rejects_action_and_live_providers_before_input(monkeypatch, spec, capsys):
    def unexpected(*args):
        pytest.fail("opened a provider before checking chat support")

    monkeypatch.setattr("freefall.providers.get_provider", unexpected)
    assert cli.main(["chat", "--provider", spec]) == 2
    assert "text provider" in capsys.readouterr().err


def test_chat_prints_action_like_text_without_starting_a_task(monkeypatch, tmp_path, capsys):
    provider = FakeProvider(script=["click 100 200\n", "第二轮"])
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: provider)
    monkeypatch.setattr("sys.stdin", StringIO("第一问\n/undo\n第二问\n"))
    monkeypatch.chdir(tmp_path)
    assert cli.main(["chat", "--provider", "fake:demo"]) == 0
    assert "click 100 200" in capsys.readouterr().out
    assert provider.calls[1]["messages"] == [Message("user", "第二问")]
    assert not list(tmp_path.iterdir())


def test_session_ends_at_eof_and_another_starts_empty(monkeypatch, tmp_path):
    model = FakeProvider(script=["one", "two"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: model)
    for question in ["old", "new"]:
        monkeypatch.setattr("sys.stdin", StringIO(question + "\n"))
        assert cli.main(["chat", "--provider", "fake:demo"]) == 0
    assert model.calls[1]["messages"] == [Message("user", "new")]


def test_switching_topics_restores_pairs_and_context_limit(monkeypatch, tmp_path, capsys):
    provider = FakeProvider(script=["一", "二", "三", "四", "五", "六"])
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: provider)
    monkeypatch.chdir(tmp_path)
    commands = (
        "one\ntwo\n/context 1\n/context\n/once aside\n/new 旅行\nother\n"
        "/topics\n/switch 1\nnext\n/switch 2\nmore\n/exit\n"
    )
    monkeypatch.setattr("sys.stdin", StringIO(commands))
    assert cli.main(["chat", "--provider", "fake:demo"]) == 0
    sent = [[m.content for m in call["messages"]] for call in provider.calls]
    assert sent == [
        ["one"],
        ["one", "一", "two"],
        ["aside"],
        ["other"],
        ["two", "二", "next"],
        ["other", "四", "more"],
    ]
    assert "旅行" in capsys.readouterr().out


def test_clear_affects_only_the_active_topic_and_invalid_commands_stay_local(monkeypatch, tmp_path):
    provider = FakeProvider(script=["old", "other", "fresh", "again"])
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: provider)
    monkeypatch.chdir(tmp_path)
    commands = (
        "A\n/new B\nB\n/context 99\n/switch 999\n/once\n/clear\nC\n/switch 1\n/rename draft\n/unknown\n//literal\n"
    )
    monkeypatch.setattr("sys.stdin", StringIO(commands))
    assert cli.main(["chat", "--provider", "fake:demo"]) == 0
    assert [len(c["messages"]) for c in provider.calls] == [1, 1, 1, 3]
    assert [m.content for m in provider.calls[-1]["messages"]] == ["A", "old", "/literal"]


def test_topic_limit_preserves_old_threads_and_numbers():
    from freefall.conversation import Topics

    topics = Topics()
    topics.current.append("first", "answer")
    for i in range(1, topics.MAX_TOPICS):
        topics.new(str(i))
    with pytest.raises(ValueError):
        topics.new("extra")
    previous = topics.active
    topics.close()
    topics.new("next")
    assert topics.active > previous
    topics.switch(1)
    assert topics.current.turns == (("first", "answer"),)


def test_recency_limit_is_a_view_over_the_retained_pairs():
    history = Conversation()
    for i in range(12):
        history.append(str(i), str(i))
    history.use_last(2)
    assert history.context == (("10", "10"), ("11", "11"))
    assert len(history.turns) == 8
    history.use_last(8)
    assert history.context == history.turns
    with pytest.raises(ValueError):
        history.use_last(0)


def test_restoring_sparse_topic_ids_keeps_the_active_context_and_allocates_a_new_id():
    from freefall.conversation import Topics

    topic = Conversation()
    topic.append("one", "first")
    topic.append("two", "second")
    topic.use_last(1)
    topics = Topics.restore({2: topic, 8: Conversation()}, active=2)
    assert topics.current.context == (("two", "second"),)
    topics.new()
    assert topics.active == 9
    with pytest.raises(ValueError):
        Topics.restore({2: topic}, active=1)


def test_close_keeps_the_remaining_topic_and_resets_the_last():
    from freefall.conversation import Topics

    topics = Topics()
    topics.current.append("work", "saved")
    topics.new("travel")
    topics.close()
    assert topics.active == 1 and topics.current.turns == (("work", "saved"),)
    topics.close()
    assert topics.active == 3 and not topics.current.turns


def test_new_topic_rejects_bad_titles_without_losing_the_active_one():
    from freefall.conversation import Topics

    topics = Topics()
    for value in ["x" * 61, "line\nbreak"]:
        with pytest.raises(ValueError):
            topics.new(value)
        assert topics.active == 1 and len(topics.by_id) == 1


@pytest.mark.parametrize("limit", [0, -1])
def test_bad_history_limits_are_rejected(limit):
    with pytest.raises(ValueError):
        Conversation(max_turns=limit)
    with pytest.raises(ValueError):
        Conversation(max_chars=limit)


def test_pins_survive_eviction_but_stay_out_of_other_topics_and_one_off_requests(tmp_path, monkeypatch, capsys):
    provider = FakeProvider(script=["ok"] * 15)
    monkeypatch.setattr("freefall.providers.get_provider", lambda *args, **kwargs: provider)
    monkeypatch.chdir(tmp_path)
    commands = [
        "/remember 代号 = 青松",
        *[str(i) for i in range(9)],
        "/context",
        "recall",
        "/once aside",
        "/new travel",
        "abroad",
        "/switch 1",
        "/remember 代号=落叶",
        "again",
        "/unpin 代号",
        "removed",
        "/remember test=pin",
        "/clear",
        "fresh",
    ]
    monkeypatch.setattr("sys.stdin", StringIO("\n".join(commands) + "\n"))
    assert cli.main(["chat", "--provider", "fake:demo"]) == 0
    sent = [call["messages"] for call in provider.calls]
    assert len(sent[9]) == 17
    assert "青松" in sent[9][-1].content and sent[9][-1].role == "user"
    assert all("青松" not in m.content for m in sent[9][:-1])
    assert sent[10] == [Message("user", "aside")]
    assert sent[11] == [Message("user", "abroad")]
    assert "落叶" in sent[12][-1].content
    assert all("青松" not in m.content for m in sent[12])
    assert sent[13][-1] == Message("user", "removed")
    assert sent[14] == [Message("user", "fresh")]
    assert "Pin: 代号 = 青松" in capsys.readouterr().out


def test_pin_limit_allows_replacing_a_fact_and_rejects_invalid_updates():
    pins = Conversation().pins
    for i in range(pins.MAX_ITEMS):
        pins.put(str(i), "old")
    pins.put("0", "new")
    for name, value in [("extra", "extra"), ("0", ""), ("0", "a" * 241), ("bad\nkey", "bad")]:
        with pytest.raises(ValueError):
            pins.put(name, value)
    assert pins.items["0"] == "new"
    assert len(pins.items) == pins.MAX_ITEMS
