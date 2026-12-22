"""Desktop control protocol: task cancellation and confirmations, offline."""
import asyncio
import io
import json
import queue
import threading

import pytest

from freefall import windows_worker as worker
from freefall.config import Config


@pytest.fixture(autouse=True)
def isolate_config(monkeypatch, tmp_path):
    monkeypatch.setattr(worker.cli, "_config_from_args", lambda args: Config(
        provider=args.provider or "fake:demo", decider=args.decider or "local", data_dir=str(tmp_path)))


@pytest.mark.parametrize("payload", [
    {}, {"type": "start", "text": []}, {"type": "start", "text": "x", "live": "true"},
    {"type": "start", "text": "x", "display": -1},
    {"type": "start", "text": "x", "display": True},
    {"type": "start", "text": "x", "mode": []},
    {"type": "start", "text": "x", "capture": {}},
])
def test_reject_invalid_request_before_any_backend_starts(payload):
    with pytest.raises(ValueError):
        worker.run_arguments(payload)


def test_fake_never_runs_live():
    with pytest.raises(ValueError, match="Demo"):
        worker.run_arguments(dict(type="start", text="hi", provider="fake:demo", live=True))


def test_session_preferences_are_validated_and_live_provider_is_applied():
    args, config = worker.run_arguments(dict(type="start", text="hi", provider="openai:test",
        live_provider="openai-realtime:test", speech_voice="openai", tts_voice="coral", speech_rate=0.8,
        confirmations=False, pointer_tolerance="assistive"))
    assert args.text == "hi" and config.live_provider == "openai-realtime:test"
    for invalid in (dict(speech_voice="invalid"), dict(speech_rate=True), dict(speech_rate=1.1),
                    dict(pointer_tolerance="invalid"), dict(confirmations="false")):
        with pytest.raises(ValueError):
            worker.run_arguments(dict(type="start", text="hi", **invalid))


def test_worker_defaults_to_dry_run_and_user_run_folder(tmp_path):
    args, config = worker.run_arguments(dict(type="start", text="hi"))
    assert not args.live and config.dry_run
    assert config.runs_dir == str(tmp_path / "runs")


def test_voice_permission_does_not_discard_initial_text():
    args, _ = worker.run_arguments(dict(type="start", text="Keep my task", voice=True, keep_alive=True))
    assert args.text == "Keep my task"


def test_persistent_voice_session_waits_for_explicit_talk_input(monkeypatch):
    messages = []

    class Client(LegacyTestClient):
        async def handle(self, message):
            messages.append(message)

    monkeypatch.setattr(worker, "WindowsSession", lambda cfg, events: Client(cfg, events))
    status = asyncio.run(worker.run_request(dict(type="start", voice=True, keep_alive=True),
        io.StringIO('{"type":"shutdown"}\n'), worker.Events(io.StringIO())))
    assert status == 0 and messages == []


def test_start_text_is_preserved_when_realtime_is_also_requested(monkeypatch):
    messages = []

    class Client(LegacyTestClient):
        async def handle(self, message):
            messages.append(message)

    monkeypatch.setattr(worker, "WindowsSession", lambda cfg, events: Client(cfg, events))
    status = asyncio.run(worker.run_request(
        dict(type="start", text="First task", realtime=True, keep_alive=True),
        io.StringIO('{"type":"shutdown"}\n'), worker.Events(io.StringIO())))
    assert status == 0
    assert messages == [dict(type="text", text="First task"), dict(type="live.start", provider=None)]


@pytest.mark.parametrize("source", ['{"type":"stop"}\n', ""])
def test_stop_and_parent_disconnect_cancel_and_release(monkeypatch, source):
    released = []

    async def run(*args, **kwargs):
        try:
            await asyncio.sleep(300)
        finally:
            released.append(True)

    monkeypatch.setattr(worker.cli, "_run_async", run)
    monkeypatch.setattr(worker, "WindowsSession", lambda cfg, events: LegacyTestClient(cfg, events))
    output = io.StringIO()
    result = asyncio.run(worker.run_request(dict(type="start", text="hi"), io.StringIO(source), worker.Events(output)))
    assert result == 130 and released == [True]
    assert "resources released" in output.getvalue()


def test_stdin_reader_drops_late_messages_after_event_loop_closes(monkeypatch):
    source = ControlPipe()
    reader_threads = []
    thread_errors = []
    original_start = threading.Thread.start

    def capture_reader(thread):
        if thread.name == "desktop-control":
            reader_threads.append(thread)
        return original_start(thread)

    monkeypatch.setattr(threading.Thread, "start", capture_reader)
    monkeypatch.setattr(
        threading, "excepthook", lambda args: thread_errors.append(args.exc_value)
    )

    class FastClient(LegacyTestClient):
        async def open(self, _options):
            self.session.job = asyncio.create_task(asyncio.sleep(0))

        async def handle(self, _message):
            pass

    monkeypatch.setattr(worker, "WindowsSession", lambda cfg, events: FastClient(cfg, events))
    result = asyncio.run(
        worker.run_request(
            dict(type="start", voice=True), source, worker.Events(io.StringIO())
        )
    )
    assert result == 0
    assert len(reader_threads) == 1

    source.lines.put('{"type":"shutdown"}\n')
    source.lines.put(None)
    reader_threads[0].join(timeout=2)

    assert not reader_threads[0].is_alive()
    assert thread_errors == []


class ControlPipe:
    def __init__(self):
        self.lines = queue.Queue()

    def __iter__(self):
        while True:
            line = self.lines.get()
            if line is None:
                return
            yield line


class LegacyTestClient:
    """Isolate pipe lifetime and routing from native/device integration."""

    def __init__(self, cfg, events):
        from types import SimpleNamespace
        self.cfg, self.events = cfg, events
        self.session = SimpleNamespace(job=None, transcription=None, stopped=set())
        self.changed = asyncio.Event()
        self.pending = {}

    async def open(self, options):
        pass

    async def handle(self, msg):
        if msg["type"] == "text":
            async def confirm(cmd, verdict):
                future = asyncio.get_running_loop().create_future()
                self.pending[1] = future
                self.events.emit("confirm", id=1, action=cmd.raw, reason=verdict.reason)
                return await future
            self.session.job = asyncio.create_task(worker.cli._run_async(None, self.cfg, confirm=confirm))
            await asyncio.sleep(0)
        elif msg["type"] == "confirm":
            future = self.pending.get(msg.get("id"))
            if future is not None:
                future.set_result(msg.get("approved") is True)

    async def close(self):
        task = self.session.job
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def test_only_matching_confirmation_is_approved(monkeypatch):
    from freefall.commands import parse_line
    from freefall.safety.gate import Verdict

    source = ControlPipe()
    output = io.StringIO()
    answers = []

    class ReplyEvents(worker.Events):
        def emit(self, kind, **data):
            super().emit(kind, **data)
            if kind == "confirm":
                source.lines.put(json.dumps(dict(type="confirm", id=data["id"] + 100, approved=True)))
                source.lines.put(json.dumps(dict(type="confirm", id=data["id"], approved=False)))

    async def run(*args, confirm, **kwargs):
        answers.append(await confirm(parse_line('type "hello"'), Verdict("confirm", "test action")))
        return 0

    monkeypatch.setattr(worker.cli, "_run_async", run)
    monkeypatch.setattr(worker, "WindowsSession", lambda cfg, events: LegacyTestClient(cfg, events))
    try:
        result = asyncio.run(worker.run_request(dict(type="start", text="hi"), source, ReplyEvents(output)))
    finally:
        source.lines.put(None)
    assert result == 0 and answers == [False]
    assert json.loads(output.getvalue())["type"] == "confirm"


def test_logs_scrub_keys_before_json_serialization(monkeypatch):
    key = "synthetic-key-for-redaction-test"
    monkeypatch.setenv("OPENAI_API_KEY", key)
    output = io.StringIO()
    worker.Events(output).log("failed with " + key)
    assert key not in output.getvalue()
    assert "[redacted]" in output.getvalue()


def test_startup_exception_is_sent_as_a_visible_error(monkeypatch):
    source = io.StringIO('{"type":"start","text":"hello","mode":"invalid"}\n')
    output = io.StringIO()
    monkeypatch.setattr(worker.sys, "stdin", source)
    monkeypatch.setattr(worker.sys, "stdout", output)
    assert worker.main() == 2
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert events[0]["type"] == "log" and "invalid mode" in events[0]["text"]
    assert events[1] == {"type": "error", "message": "ValueError: invalid mode"}
    assert events[2] == {"type": "exit", "code": 2}


def test_malformed_ipc_type_emits_error_and_worker_keeps_running(monkeypatch):
    source = ControlPipe()
    source.lines.put('{"type": []}\n')
    source.lines.put('{"type": "shutdown"}\n')
    output = io.StringIO()
    class TypeErrorClient(LegacyTestClient):
        async def handle(self, message):
            if not isinstance(message["type"], str):
                raise TypeError("message type must be text")

    monkeypatch.setattr(worker, "WindowsSession", lambda cfg, events: TypeErrorClient(cfg, events))
    status = asyncio.run(worker.run_request(
        dict(type="start", text="hi"), source, worker.Events(output)
    ))
    events = [json.loads(line) for line in output.getvalue().splitlines()]
    assert status == 0
    assert any(event["type"] == "error" and event["message"] == "message type must be text" for event in events)
