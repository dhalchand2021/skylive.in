"""A transient model blip before any line of the turn went out is retried once.

TLS certificate verification failures are never retried, even when wrapped by
HTTPX. If an earlier action already ran, the error tells the user to check the
app before repeating any steps.
"""

import asyncio
import ssl

import httpx
import pytest

from freefall.decide.fake import FakeDecider
from freefall.providers.base import ProviderError, blip_delay, next_step
from freefall.providers.fake import FakeProvider
from test_brain import _clicks, _live

REQ = httpx.Request("POST", "https://model.example.invalid/v1")


class Planner(FakeProvider):
    def __init__(self, *replies):
        super().__init__()
        self._replies = list(replies)
        self.calls = []

    async def stream(self, messages, **kwargs):
        self.calls.append(messages)
        reply = self._replies.pop(0) if self._replies else 'done "ok"\n'
        if isinstance(reply, BaseException):
            raise reply
        if isinstance(reply, list):
            for item in reply:
                if isinstance(item, BaseException):
                    raise item
                yield item
            return
        yield reply


def run(*replies, max_turns=3, stop_during_wait=False):
    brain, _, backend, _ = _live(
        "", decider=FakeDecider({"risk": 0, "step_done": 0.99}), max_turns=max_turns, early_done_threshold=None
    )
    provider = Planner(*replies)
    brain.provider = provider
    waits = []

    async def wait(seconds):
        waits.append(seconds)
        if stop_during_wait:
            brain.killswitch.trigger("stopped")

    brain._blip_sleep = wait
    try:
        result = asyncio.run(brain.run("check the page"))
        return result, provider, backend, waits
    finally:
        brain.tasks.close()


@pytest.mark.parametrize(
    "exc",
    [
        ProviderError("HTTP 503 from x", status=503),
        ProviderError("HTTP 429 from x", status=429),
        httpx.ReadTimeout("timeout", request=REQ),
        httpx.ConnectError("refused", request=REQ),
    ],
)
def test_a_blip_before_any_line_is_planned_once_more(exc):
    result, provider, backend, waits = run(exc, "click 100 200\n", max_turns=1)
    assert result.status != "error", result.error
    assert len(provider.calls) == 2 and _clicks(backend) == 1
    assert waits == [1.0]


def test_raw_bad_record_mac_is_retried_once_and_never_replays_a_dispatched_line():
    error = ssl.SSLError(1, "[SSL: SSLV3_ALERT_BAD_RECORD_MAC] ssl/tls alert bad record mac (_ssl.c:2660)")
    result, provider, backend, waits = run(error, "click 100 200\n", max_turns=1)
    assert result.status != "error", result.error
    assert waits == [1.0] and len(provider.calls) == 2
    assert _clicks(backend) == 1

    result, provider, _, waits = run(["click 100 200\n", error], "click 100 200\n")
    assert result.status == "error"
    assert waits == [] and len(provider.calls) == 1


def test_raw_tls_error_does_not_retry_past_stop_or_a_second_failure():
    error = ssl.SSLEOFError(8, "EOF occurred in violation of protocol")
    result, provider, _, waits = run(error, error, 'done "never"\n')
    assert result.status == "error"
    assert waits == [1.0] and len(provider.calls) == 2
    result, provider, _, waits = run(error, 'done "never"\n', stop_during_wait=True)
    assert result.status == "stopped"
    assert waits == [1.0] and len(provider.calls) == 1


def test_tls_retry_targets_record_failures_and_dropped_streams():
    error = ssl.SSLError(1, "alert")
    error.reason = "SSLV3_ALERT_BAD_RECORD_MAC"
    wrapped = ProviderError("stream failed")
    wrapped.__cause__ = error
    assert blip_delay(wrapped) == 1.0
    assert next_step(error).startswith("Check your connection")
    assert blip_delay(ssl.SSLCertVerificationError(1, "certificate verify failed")) is None
    assert blip_delay(ssl.SSLError(1, "[SSL: WRONG_VERSION_NUMBER] wrong version number")) is None
    assert blip_delay(httpx.UnsupportedProtocol("unsupported URL", request=REQ)) is None


@pytest.mark.parametrize("wrapper", [httpx.ConnectError, httpx.ReadError])
@pytest.mark.parametrize("previous_click", [False, True])
def test_wrapped_certificate_failure_stops_without_replaying_the_turn(wrapper, previous_click):
    from freefall.server.session import failure_message, failure_note

    # The outer exceptions carry no certificate text. Inspect the cause chain.
    transport = wrapper("TLS setup failed", request=REQ)
    transport.__cause__ = ssl.SSLCertVerificationError(1, "certificate verify failed")
    exc = ProviderError("stream failed")
    exc.__cause__ = transport
    replies = ["click 100 200\n"] if previous_click else []
    result, provider, backend, waits = run(*replies, exc, 'done "unexpected retry"\n')

    assert result.status == "error"
    assert len(provider.calls) == len(replies) + 1 and waits == []
    assert _clicks(backend) == len(replies)
    message = failure_message(result)
    assert failure_note(result, message) == message
    assert "certificate" in message.lower() and "try again" not in message.lower()
    assert ("An action already ran. Check the app" in message) == previous_click


def test_http_certificate_marker_and_transient_tls_disconnect():
    error = httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed", request=REQ)
    assert blip_delay(error) is None
    assert "certificate" in next_step(error).lower()

    dropped = httpx.ReadError("stream closed", request=REQ)
    dropped.__cause__ = ssl.SSLEOFError(8, "unexpected EOF")
    result, provider, backend, waits = run(dropped, dropped, "click 1 1\n")
    assert result.status == "error" and _clicks(backend) == 0
    assert len(provider.calls) == 2 and waits == [1.0]


def test_retry_after_is_honoured_up_to_five_seconds():
    assert blip_delay(ProviderError("HTTP 429 from x", status=429, retry_after=3)) == 3
    assert blip_delay(ProviderError("HTTP 429 from x", status=429, retry_after=120)) == 5


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("certificate", [False, True])
def test_disconnect_after_a_click_receipt_gives_safe_recovery_advice(dry_run, certificate):
    from freefall.server.session import failure_message, failure_note
    from test_brain import make

    brain, _, backend, _ = make(
        "", decider=FakeDecider({"risk": 0}), dry_run=dry_run, max_turns=2, early_done_threshold=None
    )
    posted = asyncio.Event()
    execute = brain.executor.execute

    async def signal_receipt(*args, **kwargs):
        receipt = await execute(*args, **kwargs)
        posted.set()
        return receipt

    class DropAfterReceipt(Planner):
        async def stream(self, messages, **kwargs):
            self.calls.append(messages)
            yield "click 100 200\n"
            await asyncio.wait_for(posted.wait(), timeout=2)
            if certificate:
                raise httpx.ReadError("connection lost", request=REQ) from ssl.SSLCertVerificationError(1, "invalid")
            raise httpx.ReadError("connection lost", request=REQ)

    brain.executor.execute = signal_receipt
    brain.provider = DropAfterReceipt()
    result = asyncio.run(brain.run("open the report"))
    assert result.status == "error" and len(brain.provider.calls) == 1
    message = failure_message(result)
    assert "connection lost" in message
    assert failure_note(result, message) == message
    if certificate:
        assert "certificate" in message.lower() and "try again" not in message.lower()
    if dry_run:
        if not certificate:
            assert "Check your connection" in message
        assert "already" not in message
    else:
        assert _clicks(backend) == 1
        assert "already" in message and "check" in message.lower()
        assert "try again" not in message.lower()


def test_exhausted_retry_on_a_later_turn_remembers_earlier_click():
    drop = httpx.ReadError("stream closed", request=REQ)
    result, provider, backend, waits = run("click 100 200\n", drop, drop)
    assert result.status == "error" and len(provider.calls) == 3
    assert _clicks(backend) == 1 and waits == [1.0]
    assert "already" in result.error and "after one retry" in result.error


def test_never_again_once_a_line_of_the_turn_went_out():
    result, provider, backend, waits = run(
        ["click 100 200\n", ProviderError("HTTP 503 from x", status=503)], 'click 100 200\ndone "twice"\n'
    )
    assert result.status == "error"
    assert len(provider.calls) == 1 and waits == [] and _clicks(backend) <= 1
