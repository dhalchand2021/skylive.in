"""Desktop control protocol: task cancellation and confirmations, offline."""
import asyncio
import io
import json
import queue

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
])
def test_reject_invalid_request_before_any_backend_starts(payload):
    with pytest.raises(ValueError):
        worker.run_arguments(payload)


def test_fake_never_runs_live():
    with pytest.raises(ValueError, match="Demo"):
        worker.run_arguments(dict(type="start", text="hi", provider="fake:demo", live=True))


def test_worker_defaults_to_dry_run_and_user_run_folder(tmp_path):
    args, config = worker.run_arguments(dict(type="start", text="hi"))
    assert not args.live and config.dry_run
    assert config.runs_dir == str(tmp_path / "runs")


@pytest.mark.parametrize("source", ['{"type":"stop"}\n', ""])
def test_stop_and_parent_disconnect_cancel_and_release(monkeypatch, source):
    released = []

    async def run(*args, **kwargs):
        try:
            await asyncio.sleep(300)
        finally:
            released.append(True)

    monkeypatch.setattr(worker.cli, "_run_async", run)
    output = io.StringIO()
    result = asyncio.run(worker.run_request(dict(type="start", text="hi"), io.StringIO(source), worker.Events(output)))
    assert result == 130 and released == [True]
    assert "resources released" in output.getvalue()


class ControlPipe:
    def __init__(self):
        self.lines = queue.Queue()

    def __iter__(self):
        while True:
            line = self.lines.get()
            if line is None:
                return
            yield line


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
