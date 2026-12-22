"""Exercise the standalone client and the real Freefall loop without a screen or network."""

import asyncio
import json
import sys
from io import BytesIO
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest
from PIL import Image

import brain_host
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from scripts import anchor_browser as anchor


@pytest.fixture
def session(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "linux")
    monkeypatch.setenv("ANCHOR_API_KEY", "offline-placeholder")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(anchor, "ask_line", lambda prompt: "live" if "'live'" in prompt else "preview")
    monitor = Mock(error=None, idle_for=lambda: 10)
    monkeypatch.setattr(anchor, "UserInputMonitor", Mock(return_value=Mock(start=lambda: monitor)))
    monkeypatch.setattr(anchor, "terminal_confirm", AsyncMock(return_value=False))
    provider = FakeProvider(script='click 15 20\ndone "clicked"\n')
    monkeypatch.setattr(anchor, "get_provider", lambda *args: provider)
    monkeypatch.setattr(anchor, "get_decider", lambda *args: FakeDecider({"risk": 0, "step_done": 1}))
    sid = str(uuid4())
    calls = []

    def respond(req):
        assert req.url.host == "api.anchorbrowser.io" and req.url.scheme == "https"
        assert req.headers["anchor-api-key"] == "offline-placeholder"
        assert req.url.path.startswith("/v1/sessions")
        path = req.url.path.removeprefix("/v1/sessions").replace(f"/{sid}", "{id}")
        calls.append((req.method, path, json.loads(req.content) if req.content else None))
        if path == "" and req.method == "POST":
            return httpx.Response(200, json={"data": {"id": sid, "cdp_url": "private-link"}})
        if path == "{id}/screenshot":
            png = BytesIO()
            Image.new("RGB", (2560, 1600), "black" if len(calls) == 2 else "white").save(png, format="PNG")
            return httpx.Response(200, content=png.getvalue())
        return httpx.Response(200, json={"data": {"status": "success"}})

    client = httpx.AsyncClient
    handler = Mock(side_effect=respond)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))
    return provider, calls, monitor, handler


def run(live=False, url="https://example.com/page", provider="ollama:vision"):
    cfg = Config(provider=provider, decider="local", max_turns=1)
    return asyncio.run(anchor.connect(cfg, url, "Open the first article", live))


def test_preview_uses_only_the_browser_frame_and_sends_no_input(session, capsys):
    provider, calls, monitor, _ = session
    assert run() == 0
    assert provider.calls[0]["images"] == 1
    assert [(method, path) for method, path, _ in calls] == [
        ("POST", ""),
        ("GET", "{id}/screenshot"),
        ("DELETE", "{id}"),
    ]
    settings = calls[0][2]["session"]
    assert settings["initial_url"] == "https://example.com/page"
    assert settings["recording"] == {"active": False}
    assert settings["domain_allowlist"] == ["example.com"]
    monitor.stop.assert_not_called()
    output = capsys.readouterr().out
    assert "would post" in output
    assert "private-link" not in output and "offline-placeholder" not in output


def test_live_maps_frame_pixels_and_posts_each_command_once(session):
    provider, calls, monitor, _ = session
    provider.scripts = ['click 15 20\nscroll 20 30 0 120\ntype "article"\ndone "filled"\n']
    assert run(live=True) == 0
    assert [(path, data) for method, path, data in calls if method == "POST" and path] == [
        ("{id}/mouse/click", {"x": 31, "y": 41, "button": "left"}),
        ("{id}/scroll", {"x": 41, "y": 61, "deltaX": 0, "deltaY": 120}),
        ("{id}/keyboard/type", {"text": "article"}),
    ]
    assert calls[-1] == ("DELETE", "{id}", None)
    monitor.stop.assert_called_once()


def test_declined_confirmation_stops_queued_input(session):
    provider, calls, _, _ = session
    provider.scripts = ['press return\ntype "should not run"\n']
    assert run(live=True) != 0
    anchor.terminal_confirm.assert_awaited_once()
    assert not any(method == "POST" and path for method, path, _ in calls)
    assert calls[-1] == ("DELETE", "{id}", None)


def test_esc_twice_during_a_request_stops_the_next_command(session):
    provider, calls, _, handler = session
    provider.scripts = ['click 15 20\ntype "not sent"\n']
    respond = handler.side_effect

    def stop_after_click(req):
        if req.url.path.endswith("/mouse/click"):
            stop = anchor.UserInputMonitor.call_args.args[0]
            stop.on_escape(1)
            stop.on_escape(1.2)
        return respond(req)

    handler.side_effect = stop_after_click
    assert run(live=True) != 0
    assert [path for method, path, _ in calls if method == "POST"] == ["", "{id}/mouse/click"]
    assert calls[-1] == ("DELETE", "{id}", None)


def test_missing_acknowledgement_stops_without_replaying_input(session):
    provider, calls, _, handler = session
    provider.scripts = ['click 15 20\ntype "not sent"\n']
    respond = handler.side_effect

    def no_ack(req):
        response = respond(req)
        return httpx.Response(200, json={}) if req.url.path.endswith("/mouse/click") else response

    handler.side_effect = no_ack
    assert run(live=True) != 0
    assert [path for method, path, _ in calls if method == "POST"] == ["", "{id}/mouse/click"]
    assert calls[-1] == ("DELETE", "{id}", None)


def test_unsupported_shortcut_never_falls_back_to_desktop_input(session):
    provider, calls, _, _ = session
    provider.scripts = ['press ctrl+l\ntype "unreachable"\n']
    assert run(live=True) != 0
    assert not any(method == "POST" and path for method, path, _ in calls)
    assert calls[-1] == ("DELETE", "{id}", None)


def test_no_session_without_consent_monitor_or_real_live_provider(session, monkeypatch):
    _, calls, monitor, _ = session
    with pytest.raises(anchor.BrowserError, match="dry-run only"):
        run(live=True, provider="fake:demo")
    monitor.error = "unavailable"
    with pytest.raises(anchor.BrowserError, match="monitor"):
        run(live=True)
    monkeypatch.setattr(anchor, "ask_line", lambda _: "")
    with pytest.raises(anchor.BrowserError, match="Aborted"):
        run()
    monkeypatch.delenv("ANCHOR_API_KEY")
    with pytest.raises(anchor.BrowserError, match="ANCHOR_API_KEY"):
        run()
    assert calls == []


@pytest.mark.parametrize("url", ["file:///tmp/file", "https://user@example.com", "http://example.com", "https://"])
def test_invalid_target_never_reaches_anchor(session, url):
    with pytest.raises(anchor.BrowserError, match="HTTPS"):
        run(url=url)
    assert not session[1]


def test_capture_error_is_scrubbed_and_ends_only_this_session(session):
    _, calls, _, handler = session
    respond = handler.side_effect
    handler.side_effect = lambda req: httpx.Response(403, text="private-body") if req.method == "GET" else respond(req)
    with pytest.raises(anchor.BrowserError, match="HTTP 403") as exc:
        run()
    assert "private-body" not in str(exc.value)
    assert calls[-1] == ("DELETE", "{id}", None)


def test_invalid_session_id_cannot_select_another_endpoint(session):
    handler = session[3]
    handler.side_effect = lambda req: httpx.Response(200, json={"data": {"id": "all"}})
    with pytest.raises(anchor.BrowserError, match="session ID"):
        run()
    handler.assert_called_once()
