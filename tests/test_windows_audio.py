"""Hardware-free tests for WindowsAudio's PCM, queue, and speech contracts."""
from __future__ import annotations

import asyncio
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from freefall import windows_audio as audio_mod


class FakeStream:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.started = False
        self.closed = False
        self.aborted = False

    def start(self):
        self.started = True

    def abort(self):
        self.aborted = True

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True

    def capture(self, pcm, status=None):
        self.kwargs["callback"](pcm, len(pcm) // 2, None, status)

    def render(self, frames):
        out = bytearray(frames * 2)
        self.kwargs["callback"](out, frames, None, None)
        return bytes(out)


class FakeSoundDevice:
    def __init__(self):
        self.inputs = []
        self.outputs = []

    def RawInputStream(self, **kwargs):
        stream = FakeStream(**kwargs)
        self.inputs.append(stream)
        return stream

    def RawOutputStream(self, **kwargs):
        stream = FakeStream(**kwargs)
        self.outputs.append(stream)
        return stream

    def query_devices(self, *, kind):
        return {"name": "fake " + kind}

    def check_input_settings(self, **kwargs):
        self.input_check = kwargs

    def check_output_settings(self, **kwargs):
        self.output_check = kwargs


def install_audio(monkeypatch):
    sd = FakeSoundDevice()
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    return sd


def test_input_is_24khz_pcm16_bounded_and_closes(monkeypatch):
    sd = install_audio(monkeypatch)
    received, errors = [], []
    audio = audio_mod.WindowsAudio(received.append, errors.append)

    async def exercise():
        assert await audio.start_input()
        stream = sd.inputs[-1]
        assert stream.kwargs["samplerate"] == 24_000
        assert stream.kwargs["channels"] == 1
        assert stream.kwargs["dtype"] == "int16"
        assert stream.kwargs["blocksize"] == 480
        for index in range(audio_mod.MAX_INPUT_CHUNKS + 5):
            stream.capture(index.to_bytes(2, "little"))
        await asyncio.sleep(0.02)
        assert len(received) == audio_mod.MAX_INPUT_CHUNKS
        assert received[0] == (5).to_bytes(2, "little")
        assert any("dropped old audio" in error for error in errors)
        await audio.stop_input()
        assert stream.closed and stream.aborted
        assert not audio.input_active
        await audio.stop_input()
        audio.close()
        audio.close()

    asyncio.run(exercise())


def test_input_device_failures_are_visible_and_optional(monkeypatch):
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    errors = []
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    assert asyncio.run(audio.start_input()) is False
    assert errors and "freefall[voice]" in errors[-1]
    assert audio.error == errors[-1]
    audio.close()


def test_play_pcm_uses_realtime_24khz_output_and_interrupt_flushes(monkeypatch):
    sd = install_audio(monkeypatch)
    errors = []
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    pcm = b"\x34\x12" * 960  # 40 ms at the fixed wire format
    assert audio.play_pcm(pcm)
    stream = sd.outputs[-1]
    assert stream.kwargs["samplerate"] == 24_000
    assert stream.kwargs["channels"] == 1
    assert stream.kwargs["dtype"] == "int16"
    assert stream.kwargs["blocksize"] == 480
    assert stream.render(480) == pcm[:960]
    assert stream.render(480) == pcm[960:]
    assert audio.play_pcm(b"odd") is False
    assert not audio.play_pcm(b"\x00" * (audio_mod.MAX_OUTPUT_BYTES + 2))
    audio.interrupt()
    assert stream.closed
    assert audio._output_bytes == 0
    audio.close()


def test_microphone_is_silenced_during_output_and_echo_tail(monkeypatch):
    sd = install_audio(monkeypatch)
    received = []
    audio = audio_mod.WindowsAudio(received.append, lambda _error: None)

    async def exercise():
        assert await audio.start_input()
        microphone = sd.inputs[-1]
        assert audio.play_pcm(b"\x01\x00" * 480)
        speaker = sd.outputs[-1]
        assert speaker.render(480) == b"\x01\x00" * 480
        microphone.capture(b"\x55\x00" * 480)
        await asyncio.sleep(0.02)
        assert received[-1] == bytes(960)
        await audio.stop_input()
        audio.close()

    asyncio.run(exercise())


def test_speak_routes_to_system_speaker_and_interrupts_active_line(monkeypatch):
    entered, released = threading.Event(), threading.Event()
    made = []

    class FakeSpeaker:
        def __init__(self):
            self.lines = []
            made.append(self)

        def speak(self, line, current):
            self.lines.append(line)
            entered.set()
            released.wait(1)
            assert not current()

        def close(self):
            self.closed = True

    monkeypatch.setattr(audio_mod, "_SystemSpeaker", FakeSpeaker)
    errors = []
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    assert audio.speak("  hello  ", cfg={"rate": 0.75, "voice": "A voice"})
    assert entered.wait(1)
    assert made[0].lines[0].text == "hello"
    assert made[0].lines[0].rate == 0.75
    audio.interrupt()
    released.set()
    audio.close()
    assert made[0].closed
    assert errors == []


def test_cloud_speech_matches_swift_request_and_streams_pcm(monkeypatch):
    sd = install_audio(monkeypatch)
    requests = []
    payload = b"\x7f\x00" * 1200

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def iter_bytes(self, chunk_size):
            assert chunk_size == audio_mod.CLOUD_CHUNK_BYTES
            yield payload[:1377]
            yield payload[1377:]

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["follow_redirects"] is False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def stream(self, method, url, **kwargs):
            requests.append((method, url, kwargs))
            return Response()

    monkeypatch.setitem(sys.modules, "httpx", SimpleNamespace(Client=Client, Timeout=lambda *args, **kwargs: (args, kwargs)))
    errors = []
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    line = audio_mod._SpeechLine("A spoken line", "openai", "nova", 0.5,
                                 {"api_key": "key-for-test", "base_url": "https://api.openai.com/v1"}, 0)
    assert audio._cloud_speak(line) is True
    method, url, request = requests[0]
    assert method == "POST"
    assert url == "https://api.openai.com/v1/audio/speech"
    assert request["headers"] == {"Authorization": "Bearer key-for-test"}
    assert request["json"] == {"model": "gpt-4o-mini-tts", "input": "A spoken line", "voice": "nova",
                               "response_format": "pcm", "speed": 1.0}
    assert audio._output_bytes == len(payload)
    assert audio._output_bytes <= audio_mod.MAX_OUTPUT_BYTES
    assert sd.outputs[-1].render(480) == payload[:960]
    assert errors == []
    audio.close()


def test_cloud_error_does_not_expose_key(monkeypatch):
    errors = []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def stream(self, *_args, **_kwargs):
            raise OSError("Authorization: Bearer secret-value")

    monkeypatch.setitem(sys.modules, "httpx", SimpleNamespace(Client=Client, Timeout=lambda *args, **kwargs: None))
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    line = audio_mod._SpeechLine("line", "openai", None, 0.5,
                                 {"api_key": "secret-value", "base_url": "https://api.openai.com/v1"}, 0)
    assert audio._cloud_speak(line) is False
    assert errors and "OSError" in errors[-1]
    assert all("secret-value" not in error for error in errors)
    audio.close()


def test_probe_checks_and_closes_real_format_without_starting_devices(monkeypatch):
    sd = install_audio(monkeypatch)
    result = audio_mod.probe(open_devices=True)
    assert result == {"sample_rate": 24_000, "channels": 1, "dtype": "int16", "sounddevice": True,
                      "input_available": True, "output_available": True, "tested_open": True,
                      "input_device": "fake input", "output_device": "fake output"}
    assert sd.input_check == {"samplerate": 24_000, "channels": 1, "dtype": "int16"}
    assert all(stream.closed for stream in [*sd.inputs, *sd.outputs])


def test_capture_dispatches_to_owning_loop_and_rejects_stale_callbacks(monkeypatch):
    sd = install_audio(monkeypatch)
    received, errors = [], []

    async def exercise():
        delivered = asyncio.Event()
        owner = threading.get_ident()

        def on_pcm(pcm):
            received.append((threading.get_ident(), pcm))
            delivered.set()

        audio = audio_mod.WindowsAudio(on_pcm, errors.append)
        try:
            assert await audio.start_input()
            old = sd.inputs[-1]
            thread = threading.Thread(target=old.capture, args=(b"\x01\x00" * 480,))
            thread.start()
            await asyncio.wait_for(delivered.wait(), 1)
            thread.join()
            assert received == [(owner, b"\x01\x00" * 480)]
            assert await audio.start_input()  # idempotent, same loop and device
            assert len(sd.inputs) == 1
            await audio.stop_input()
            assert await audio.start_input()
            old.capture(b"\x02\x00" * 480)
            await asyncio.sleep(0)
            assert len(received) == 1
        finally:
            audio.close()
        assert all(stream.closed for stream in sd.inputs)

    asyncio.run(exercise())
    assert errors == []


def test_cancelled_device_start_closes_even_if_portaudio_finishes_later(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    made = []

    class BlockingStream(FakeStream):
        def start(self):
            entered.set()
            assert release.wait(2)
            super().start()

    def create(**kwargs):
        stream = BlockingStream(**kwargs)
        made.append(stream)
        return stream

    sd = FakeSoundDevice()
    sd.RawInputStream = create
    monkeypatch.setattr(audio_mod, "_load_sounddevice", lambda: sd)
    audio = audio_mod.WindowsAudio(lambda _pcm: None, lambda _error: None)

    async def exercise():
        task = asyncio.create_task(audio.start_input())
        assert await asyncio.to_thread(entered.wait, 1)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not audio.input_active
        assert made[0].closed
        audio.close()

    asyncio.run(exercise())


def test_failed_device_start_releases_partially_open_stream(monkeypatch):
    made = []

    class BrokenStream(FakeStream):
        def start(self):
            raise OSError("device access denied")

    def create(**kwargs):
        stream = BrokenStream(**kwargs)
        made.append(stream)
        return stream

    monkeypatch.setattr(audio_mod, "_load_sounddevice", lambda: SimpleNamespace(RawInputStream=create))
    errors = []
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    assert asyncio.run(audio.start_input()) is False
    assert made[0].closed and made[0].aborted
    assert not audio.input_active
    assert errors and "device access denied" in errors[-1]
    audio.close()


def test_capture_bounds_pending_data_and_scheduled_loop_handles():
    class Loop:
        def __init__(self):
            self.pending = []

        def call_soon_threadsafe(self, callback, *args):
            self.pending.append((callback, args))

        call_soon = call_soon_threadsafe

    loop = Loop()
    received = []
    audio = audio_mod.WindowsAudio(received.append, lambda _error: None)
    audio._input_generation = 1
    audio._want_input = True
    for index in range(100):
        audio._capture(index.to_bytes(2, "little"), 1, loop, None)
    assert len(loop.pending) == 1
    assert len(audio._input_pending) == audio_mod.MAX_INPUT_CHUNKS
    while loop.pending:
        callback, args = loop.pending.pop(0)
        callback(*args)
        assert len(loop.pending) <= 1
    assert received == [index.to_bytes(2, "little") for index in range(75, 100)]
    audio.close()


def test_capture_drain_discards_pending_audio_if_loop_closes():
    class Loop:
        def __init__(self):
            self.pending = []
            self.closed = False

        def call_soon_threadsafe(self, callback, *args):
            self.pending.append((callback, args))

        def call_soon(self, *args):
            if self.closed:
                raise RuntimeError("Event loop is closed")
            self.pending.append(args)

    loop = Loop()
    received = []
    audio = audio_mod.WindowsAudio(received.append, lambda _error: None)
    audio._input_generation = 1
    audio._want_input = True
    for index in range(10):
        audio._capture(index.to_bytes(2, "little"), 1, loop, None)
    callback, args = loop.pending.pop(0)
    loop.closed = True
    callback(*args)
    assert len(received) == 4
    assert not audio._input_pending and not audio._input_scheduled
    audio.close()


def test_output_buffer_is_bounded_zero_filled_and_not_reopened_after_close(monkeypatch):
    sd = install_audio(monkeypatch)
    errors = []
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    full = b"\x03\x00" * (audio_mod.MAX_OUTPUT_BYTES // 2)
    assert audio.play_pcm(full)
    assert not audio.play_pcm(b"\x01\x00")
    assert audio._output_bytes == audio_mod.MAX_OUTPUT_BYTES
    assert errors and "Speaker queue full" in errors[-1]
    stream = sd.outputs[-1]
    assert stream.render(len(full) // 2 + 2) == full + bytes(4)
    assert stream.render(480) == bytes(960)
    audio.close()
    assert stream.closed
    assert not audio.play_pcm(b"\x01\x00")
    assert len(sd.outputs) == 1


def test_interrupt_drops_cloud_chunks_that_arrive_after_cancellation(monkeypatch):
    sd = install_audio(monkeypatch)
    audio = audio_mod.WindowsAudio(lambda _pcm: None, lambda _error: None)

    class Response:
        status_code = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def close(self):
            pass

        def iter_bytes(self, **_kwargs):
            yield b"\x01\x00" * 480
            audio.interrupt()
            yield b"\x02\x00" * 480

    class Client:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def close(self):
            pass

        def stream(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setitem(sys.modules, "httpx", SimpleNamespace(Client=Client, Timeout=lambda *args, **kwargs: None))
    line = audio_mod._SpeechLine("line", "openai", "alloy", 0.5, {"api_key": "test-key"}, 0)
    assert audio._cloud_speak(line)
    assert audio._output_bytes == 0
    assert len(sd.outputs) == 1 and sd.outputs[0].closed
    audio.close()


def test_cloud_without_key_falls_back_to_local_voice_in_same_worker(monkeypatch):
    done = threading.Event()
    lines, errors = [], []

    class Speaker:
        def speak(self, line, current):
            assert current()
            lines.append(line)
            done.set()

        def close(self):
            pass

    monkeypatch.setattr(audio_mod, "_SystemSpeaker", Speaker)
    monkeypatch.setattr(audio_mod.WindowsAudio, "_cloud_key", staticmethod(lambda _cfg: None))
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    try:
        assert audio.speak("local fallback", "openai", {"voice": "nova"})
        assert done.wait(1)
    finally:
        audio.close()
    assert lines[0].engine == "system"
    assert lines[0].voice is None
    assert any("no OpenAI key" in error for error in errors)
    assert not audio._speech_thread.is_alive()


def test_system_sapi_uses_literal_text_rate_and_releases_com_on_owner_thread(monkeypatch):
    owner = threading.get_ident()
    init, uninit, calls = [], [], []
    default = SimpleNamespace(Id="default", GetDescription=lambda: "Default")
    selected = SimpleNamespace(Id="voice-id", GetDescription=lambda: "Selected voice")

    class Voice:
        Voice = default
        Rate = 0

        def GetVoices(self):
            return SimpleNamespace(Count=2, Item=lambda index: [default, selected][index])

        def Speak(self, text, flags):
            calls.append((threading.get_ident(), text, flags, self.Voice, self.Rate))

        def WaitUntilDone(self, milliseconds):
            assert milliseconds == 20
            return True

    voice = Voice()
    com = SimpleNamespace(CoInitialize=lambda: init.append(threading.get_ident()),
                          CoUninitialize=lambda: uninit.append(threading.get_ident()))
    client = SimpleNamespace(CreateObject=lambda name, dynamic: voice)
    com.client = client
    monkeypatch.setattr(audio_mod.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "comtypes", com)
    monkeypatch.setitem(sys.modules, "comtypes.client", client)
    speaker = audio_mod._SystemSpeaker()
    speaker.speak(audio_mod._SpeechLine("<literal text>", "system", "voice-id", 0.75, None, 0), lambda: True)
    speaker.close()
    assert init == uninit == [owner]
    assert calls[0] == (owner, "<literal text>", 17, selected, 5)
    assert calls[-1][1:3] == ("", 3)


def test_speech_queue_is_bounded_and_interrupt_drops_queued_lines(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    errors = []

    class Speaker:
        def speak(self, line, current):
            entered.set()
            assert release.wait(2)

        def close(self):
            pass

    monkeypatch.setattr(audio_mod, "_SystemSpeaker", Speaker)
    audio = audio_mod.WindowsAudio(lambda _pcm: None, errors.append)
    try:
        assert audio.speak("first")
        assert entered.wait(1)
        for _ in range(audio_mod.MAX_SPEECH_LINES):
            assert audio.speak("x" * 6000)
        assert not audio.speak("overflow")
        assert len(audio._speech_pending) == audio_mod.MAX_SPEECH_LINES
        assert all(len(line.text) == 4000 for line in audio._speech_pending)
        audio.interrupt()
        assert len(audio._speech_pending) == 0
    finally:
        release.set()
        audio.close()
    assert errors and any("Speech queue full" in error for error in errors)


def test_sapi_selects_installed_voice_when_default_is_missing(monkeypatch):
    token = SimpleNamespace(Id="installed", GetDescription=lambda: "Installed")
    selected, released = [], []

    class Voice:
        @property
        def Voice(self):
            raise OSError("default voice is unavailable")

        @Voice.setter
        def Voice(self, value):
            selected.append(value)

        def GetVoices(self):
            return SimpleNamespace(Count=1, Item=lambda _index: token)

        def Speak(self, *_args):
            raise OSError("headless audio output unavailable")

    client = SimpleNamespace(CreateObject=lambda *_args, **_kwargs: Voice())
    com = SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: released.append(True), client=client)
    monkeypatch.setattr(audio_mod.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "comtypes", com)
    monkeypatch.setitem(sys.modules, "comtypes.client", client)
    speaker = audio_mod._SystemSpeaker()
    assert selected == [token]
    speaker.close()
    assert released == [True]
