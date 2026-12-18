"""Exercise the local decoder transport with in-memory audio and a fake decoder."""

import socket
import threading

import pytest

from freefall.audio import local_speech as speech
from freefall.audio import speech_worker as worker


class Decoder:
    def transcribe(self, pcm, rate, language):
        assert rate == 24000
        return language + ":" + pcm.decode()


@pytest.fixture
def launched(monkeypatch):
    instances = []

    class Process:
        def __init__(self, args, **kw):
            self.args, self.kw = args, kw
            self.pipe = socket.socket(fileno=socket.dup(kw["pass_fds"][0]))
            self.thread = threading.Thread(target=self.run, daemon=True)
            self.thread.start()
            instances.append(self)

        def run(self):
            with self.pipe:
                worker.serve(self.pipe, Decoder())

        def wait(self, timeout=None):
            self.thread.join(timeout=timeout)
            assert not self.thread.is_alive()
            return 0

    monkeypatch.setattr(worker.subprocess, "Popen", Process)
    monkeypatch.setattr(speech, "_model", None)
    monkeypatch.setattr(speech, "_isolate", True)
    monkeypatch.setattr(speech, "problem", lambda spec: None)
    try:
        yield instances
    finally:
        speech._unload()


def test_uses_one_private_worker_and_preserves_the_language_hint(launched, monkeypatch):
    monkeypatch.setenv("FREEFALL_OWNER_TOKEN", "fixture")
    monkeypatch.setenv("PROVIDER_API_KEY", "fixture")
    spec = speech.DEFAULT
    assert speech._run(spec, None) == ""
    assert speech._run(spec, "line\nč".encode(), 24000, "de") == "de:line\nč"
    assert speech._run(spec, b"next utterance", 24000, "en") == "en:next utterance"
    assert len(launched) == 1
    p = launched[0]
    assert "FREEFALL_OWNER_TOKEN" not in p.kw["env"] and "PROVIDER_API_KEY" not in p.kw["env"]
    assert len(p.kw["pass_fds"]) == 1
    assert "next utterance" not in str(p.args)
    speech._unload()
    assert not p.thread.is_alive()


def test_worker_disconnect_cannot_replay_or_corrupt_a_later_request(launched):
    spec = speech.DEFAULT
    speech._run(spec, None)
    launched[0].pipe.shutdown(socket.SHUT_RDWR)
    with pytest.raises(speech.LocalSpeechError, match="repeat"):
        speech._run(spec, b"old", 24000)
    assert speech._model is None
    assert speech._run(spec, b"new", 24000, "en") == "en:new"
    assert len(launched) == 2 and not launched[0].thread.is_alive()


def test_switching_model_releases_the_first_worker(launched):
    speech._run(speech.DEFAULT, None)
    speech._run("whisper:small", None)
    assert len(launched) == 2
    assert not launched[0].thread.is_alive()
    assert launched[1].thread.is_alive()


def test_local_fallback_when_client_cannot_start_a_helper(launched, monkeypatch):
    def unavailable(*a, **kw):
        raise OSError("unavailable")

    monkeypatch.setattr(worker.subprocess, "Popen", unavailable)
    monkeypatch.setattr(speech, "Model", lambda spec: Decoder())
    assert speech._run(speech.DEFAULT, b"local", 24000, "fr") == "fr:local"
    assert not launched


def test_rejects_an_oversized_or_incomplete_result():
    a, b = socket.socketpair()
    with a, b:
        worker._send(a, b"1234")
        with pytest.raises(ValueError, match="packet"):
            worker._receive(b, 3)
    a, b = socket.socketpair()
    with a, b:
        a.sendall(b"\x00\x00\x00\x08abc")
        a.shutdown(socket.SHUT_WR)
        with pytest.raises(EOFError):
            worker._receive(b, 8)
