"""Windows microphone, interruptible PCM playback, and queued system/cloud speech.

Only microphone/playback need the optional sounddevice (voice) extra. SAPI uses
Windows' installed voices via the existing Windows comtypes dependency. No GUI
or asyncio loop is created here. on_pcm runs on the loop of start_input;
on_error can run on any thread and should enqueue GUI notifications.

speak(text, voice="system" | "openai" | "off", cfg=None) accepts a Config for
credentials/endpoints or a mapping with engine, enabled, voice, rate (0..1),
api_key, and base_url. The cloud engine matches Speech.swift: gpt-4o-mini-tts,
PCM16 mono 24 kHz, alloy by default; missing keys fall back to SAPI. Microphone
samples are replaced by silence during speaker output and its short echo tail.
This is half duplex, not acoustic echo cancellation; start_input interrupts
replies to support push to talk, and can be left running for continuous input.
"""
from __future__ import annotations

import asyncio
import collections
import math
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

SAMPLE_RATE = 24_000
CHANNELS = 1
SAMPLE_BYTES = 2
BLOCK_FRAMES = 480  # 20 ms, on the wire and at the devices
MAX_INPUT_CHUNKS = 25  # 500 ms; retain recent microphone audio under load
MAX_OUTPUT_BYTES = SAMPLE_RATE * SAMPLE_BYTES * 2  # two seconds
MAX_SPEECH_LINES = 16
CLOUD_CHUNK_BYTES = 4_800
CLOUD_VOICES = frozenset(("alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer"))
ECHO_TAIL_SECONDS = 0.15


def _load_sounddevice():
    try:
        import sounddevice
    except (ImportError, OSError) as exc:
        raise RuntimeError("Audio needs sounddevice/PortAudio: install the freefall[voice] extra.") from exc
    return sounddevice


def system_voice_names() -> tuple[str, ...]:
    """Return installed SAPI voice descriptions without opening audio devices."""
    if sys.platform != "win32":
        return ()
    import comtypes
    import comtypes.client

    comtypes.CoInitialize()
    speaker = voices = None
    try:
        speaker = comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)
        voices = speaker.GetVoices()
        return tuple(voices.Item(index).GetDescription() for index in range(voices.Count))
    finally:
        voices = None
        speaker = None
        comtypes.CoUninitialize()


def _setting(cfg: Any, name: str, default: Any = None) -> Any:
    return cfg.get(name, default) if isinstance(cfg, Mapping) else getattr(cfg, name, default)


@dataclass(frozen=True)
class _SpeechLine:
    text: str
    engine: str
    voice: str | None
    rate: float
    cfg: Any
    generation: int


class _SystemSpeaker:
    """COM is initialized, used, and released on the single speech thread."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("System speech requires Windows SAPI.")
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        self._comtypes = comtypes
        try:
            self._voice = comtypes.client.CreateObject("SAPI.SpVoice", dynamic=True)
            try:
                self._default_voice = self._voice.Voice
            except Exception:
                # Service/remote sessions can have installed tokens but no
                # selected default voice. Choose an installed token explicitly.
                voices = self._voice.GetVoices()
                if not voices.Count:
                    raise RuntimeError("No SAPI voice is installed; add a Windows speech voice.") from None
                self._default_voice = voices.Item(0)
                self._voice.Voice = self._default_voice
        except BaseException:
            self._voice = None
            self._default_voice = None
            comtypes.CoUninitialize()
            raise

    def speak(self, line: _SpeechLine, current: Callable[[], bool]) -> None:
        self._voice.Voice = self._default_voice
        if line.voice:
            voices = self._voice.GetVoices()
            wanted = line.voice.casefold()
            for index in range(voices.Count):
                candidate = voices.Item(index)
                if wanted in (candidate.Id.casefold(), candidate.GetDescription().casefold()):
                    self._voice.Voice = candidate
                    break
            else:
                raise RuntimeError("The selected SAPI voice is not installed.")
        self._voice.Rate = round((line.rate - 0.5) * 20)
        if not current():
            return
        # SVSFlagsAsync | SVSFIsNotXML: speak literal text, including angle brackets.
        self._voice.Speak(line.text, 1 | 16)
        try:
            while current():
                if self._voice.WaitUntilDone(20):
                    return
        finally:
            # SVSFlagsAsync | SVSFPurgeBeforeSpeak, always on the COM owner thread.
            self._voice.Speak("", 1 | 2)

    def close(self) -> None:
        try:
            self._voice.Speak("", 1 | 2)
        except Exception:
            pass  # An unavailable audio device must not prevent COM teardown.
        finally:
            self._voice = None
            self._default_voice = None
            self._comtypes.CoUninitialize()


class WindowsAudio:
    """One owned input device, output device, and bounded speech worker.

    start_input/stop_input are async and may be called repeatedly. start_input
    returns True on success, False with on_error on device failure. Other calls
    are synchronous/thread safe. play_pcm returns False for invalid/overflowed
    audio; speak queues at most 16 lines of 4,000 characters. interrupt discards
    queued speech and PCM; close additionally releases devices and the worker.
    """

    def __init__(self, on_pcm: Callable[[bytes], None], on_error: Callable[[str], None]) -> None:
        if not callable(on_pcm) or not callable(on_error):
            raise TypeError("on_pcm and on_error must be callable")
        self._on_pcm, self._on_error = on_pcm, on_error
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._input_io = threading.Lock()
        self._output_io = threading.Lock()
        self._closed = False
        self._generation = 0
        self._input_generation = 0
        self._input_stream_generation = 0
        self._want_input = False
        self._input_stream = None
        self._input_loop = None
        self._input_pending: collections.deque[bytes] = collections.deque()
        self._input_scheduled = False
        self._output_stream = None
        self._output_pending: collections.deque[bytes] = collections.deque()
        self._output_bytes = 0
        self._mute_until = 0.0
        self._speaker_busy = False
        self._speech_pending: collections.deque[_SpeechLine] = collections.deque()
        self._speech_thread: threading.Thread | None = None
        self._response = None
        self._http_client = None
        self._last_error: str | None = None
        self._last_error_at = 0.0

    @property
    def input_active(self) -> bool:
        with self._lock:
            return self._want_input and self._input_stream is not None and not self._closed

    @property
    def error(self) -> str | None:
        with self._lock:
            return self._last_error

    def _report(self, message: str) -> None:
        with self._lock:
            now = time.monotonic()
            repeat = self._last_error == message and now - self._last_error_at < 1.0
            self._last_error, self._last_error_at = message, now
        if not repeat:
            try:
                self._on_error(message)
            except Exception:
                pass  # A UI callback must never escape a PortAudio/COM thread.

    async def start_input(self) -> bool:
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._closed:
                return False
            if self.input_active and self._input_loop is not loop:
                raise RuntimeError("Microphone input already belongs to another asyncio loop.")
        self.interrupt()
        with self._lock:
            if self._closed:
                return False
            if self.input_active:
                return True
            self._input_generation += 1
            token = self._input_generation
            self._want_input = True
            self._input_loop = loop
            self._input_pending.clear()
            self._input_scheduled = False
        try:
            return await asyncio.to_thread(self._open_input, token, loop)
        except asyncio.CancelledError:
            with self._lock:
                if token != self._input_generation:
                    raise
                self._input_generation += 1
                token = self._input_generation
                self._want_input = False
                self._input_pending.clear()
            await asyncio.to_thread(self._stop_input_device, token)
            raise

    def _open_input(self, token: int, loop) -> bool:
        with self._input_io:
            with self._lock:
                if self._closed or token != self._input_generation or not self._want_input:
                    return False
                old, self._input_stream = self._input_stream, None
            self._dispose_stream(old)
            stream = None
            try:
                sd = _load_sounddevice()
                stream = sd.RawInputStream(
                    samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16",
                    blocksize=BLOCK_FRAMES, latency="low",
                    callback=lambda data, frames, timing, status: self._capture(data, token, loop, status),
                )
                stream.start()
                with self._lock:
                    if not self._closed and token == self._input_generation and self._want_input:
                        self._input_stream = stream
                        self._input_stream_generation = token
                        return True
                self._dispose_stream(stream)
                return False
            except Exception as exc:
                self._dispose_stream(stream)
                with self._lock:
                    current = token == self._input_generation and not self._closed
                    if current:
                        self._want_input = False
                        self._input_pending.clear()
                if current:
                    detail = str(exc) or type(exc).__name__
                    self._report(f"Microphone unavailable at 24 kHz mono PCM16: {detail}")
                return False

    async def stop_input(self) -> None:
        with self._lock:
            self._input_generation += 1
            token = self._input_generation
            self._want_input = False
            self._input_pending.clear()
            self._input_scheduled = False
        await asyncio.to_thread(self._stop_input_device, token)

    def _stop_input_device(self, token: int) -> None:
        with self._input_io:
            with self._lock:
                if self._input_stream_generation >= token:
                    return
                stream, self._input_stream = self._input_stream, None
            self._dispose_stream(stream)

    def _capture(self, data, token: int, loop, status) -> None:
        if status:
            self._report("Microphone overflow or device warning; some audio may be lost.")
        pcm = bytes(data)
        if not pcm or len(pcm) % SAMPLE_BYTES:
            return
        with self._lock:
            if self._closed or not self._want_input or token != self._input_generation:
                return
            if self._speaker_busy or self._output_bytes or time.monotonic() < self._mute_until:
                pcm = bytes(len(pcm))
            overflow = len(self._input_pending) >= MAX_INPUT_CHUNKS
            if overflow:
                self._input_pending.popleft()
            self._input_pending.append(pcm)
            schedule = not self._input_scheduled
            self._input_scheduled = True
        if overflow:
            self._report("Microphone queue full; dropped old audio to keep input responsive.")
        if schedule:
            try:
                loop.call_soon_threadsafe(self._drain_input, token, loop)
            except RuntimeError:
                with self._lock:
                    if token == self._input_generation:
                        self._input_pending.clear()
                        self._input_scheduled = False

    def _drain_input(self, token: int, loop) -> None:
        # Bound both data and scheduled loop handles; one drain exists per capture.
        for _ in range(4):
            with self._lock:
                if self._closed or token != self._input_generation or not self._want_input:
                    return
                if not self._input_pending:
                    self._input_scheduled = False
                    return
                pcm = self._input_pending.popleft()
            try:
                self._on_pcm(pcm)
            except Exception:
                self._report("Microphone consumer failed; audio chunk was discarded.")
        try:
            loop.call_soon(self._drain_input, token, loop)
        except RuntimeError:
            with self._lock:
                if token == self._input_generation:
                    self._input_pending.clear()
                    self._input_scheduled = False

    def _ensure_output(self, generation: int) -> bool:
        with self._output_io:
            with self._lock:
                if self._closed or generation != self._generation:
                    return False
                if self._output_stream is not None:
                    return True
            stream = None
            try:
                sd = _load_sounddevice()
                stream = sd.RawOutputStream(
                    samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16",
                    blocksize=BLOCK_FRAMES, latency="low", callback=self._render_output,
                )
                stream.start()
                with self._lock:
                    if not self._closed and generation == self._generation:
                        self._output_stream = stream
                        return True
                self._dispose_stream(stream)
            except Exception as exc:
                self._dispose_stream(stream)
                detail = str(exc) or type(exc).__name__
                self._report(f"Speaker unavailable at 24 kHz mono PCM16: {detail}")
            return False

    def play_pcm(self, pcm: bytes) -> bool:
        """Queue raw little-endian PCM16 mono 24 kHz, without a WAV header.

        External producers never block for buffer space. Excess/invalid audio
        returns False and reports on_error. Cloud TTS uses bounded backpressure.
        """
        with self._lock:
            generation = self._generation
        return self._enqueue_pcm(pcm, generation, wait=False)

    def _enqueue_pcm(self, pcm: bytes, generation: int, *, wait: bool) -> bool:
        if not isinstance(pcm, (bytes, bytearray, memoryview)):
            self._report("Playback expects PCM16 bytes.")
            return False
        if not pcm:
            return True
        if len(pcm) % SAMPLE_BYTES or len(pcm) > MAX_OUTPUT_BYTES:
            self._report("Playback expects even PCM16 chunks of at most two seconds.")
            return False
        if not self._ensure_output(generation):
            return False
        with self._condition:
            while not self._closed and generation == self._generation:
                if self._output_bytes + len(pcm) <= MAX_OUTPUT_BYTES:
                    self._output_pending.append(bytes(pcm))
                    self._output_bytes += len(pcm)
                    return True
                if not wait:
                    break
                self._condition.wait(0.1)
            current = not self._closed and generation == self._generation
        if current:
            self._report("Speaker queue full; audio chunk was discarded.")
        return False

    def _render_output(self, outdata, frames, timing, status) -> None:
        outdata[:] = bytes(len(outdata))
        target = memoryview(outdata).cast("B")
        offset = 0
        with self._condition:
            while self._output_pending and offset < len(target):
                chunk = self._output_pending.popleft()
                size = min(len(chunk), len(target) - offset)
                target[offset:offset + size] = chunk[:size]
                offset += size
                self._output_bytes -= size
                if size < len(chunk):
                    self._output_pending.appendleft(chunk[size:])
            if offset:
                self._mute_until = time.monotonic() + frames / SAMPLE_RATE + ECHO_TAIL_SECONDS
            self._condition.notify_all()
        if status:
            self._report("Speaker underflow or device warning; some audio may be lost.")

    def speak(self, text: str, voice: str = "system", cfg=None) -> bool:
        """Queue a line. cfg may override engine, voice, rate, and enabled.

        cfg=Config() uses its key lookup and endpoint. A settings mapping can
        contain api_key/base_url explicitly; keys are never included in errors.
        """
        if not isinstance(text, str) or not text.strip():
            return False
        engine = str(_setting(cfg, "engine", voice)).lower()
        if not _setting(cfg, "enabled", True) or engine in ("off", "none", "disabled"):
            return False
        if engine not in ("system", "openai"):
            self._report("Unknown speech engine; choose system, openai, or off.")
            return False
        try:
            rate = float(_setting(cfg, "rate", 0.5))
            if not math.isfinite(rate):
                raise ValueError
            rate = min(1.0, max(0.0, rate))
        except (TypeError, ValueError):
            self._report("Speech rate must be a number between 0 and 1.")
            return False
        selected_voice = _setting(cfg, "voice")
        if selected_voice is not None and not isinstance(selected_voice, str):
            self._report("Speech voice must be an installed voice name or a cloud voice name.")
            return False
        with self._condition:
            if self._closed:
                return False
            if len(self._speech_pending) >= MAX_SPEECH_LINES:
                full = True
            else:
                full = False
                self._speech_pending.append(_SpeechLine(text.strip()[:4_000], engine, selected_voice,
                                                       rate, cfg, self._generation))
                if self._speech_thread is None:
                    self._speech_thread = threading.Thread(target=self._speech_main,
                                                           name="freefall-windows-speech", daemon=True)
                    self._speech_thread.start()
                self._condition.notify_all()
        if full:
            self._report("Speech queue full; reply was discarded.")
        return not full

    def _current(self, generation: int) -> bool:
        with self._lock:
            return not self._closed and generation == self._generation

    @staticmethod
    def _cloud_key(cfg) -> str | None:
        key = _setting(cfg, "api_key")
        if callable(key):
            key = key("openai")
        if isinstance(key, str) and key.strip():
            return key.strip()
        names = _setting(cfg, "key_envs", {}).get("openai", ["OPENAI_API_KEY"])
        for name in names:
            if os.environ.get(name, "").strip():
                return os.environ[name].strip()
        if sys.platform == "win32":
            from .windows_credentials import get_key
            for name in names:
                value = get_key(name)
                if value:
                    return value.strip()
        return None

    def _cloud_speak(self, line: _SpeechLine) -> bool:
        """Return True if any PCM was queued; failures before playback use SAPI."""
        played = False
        try:
            key = self._cloud_key(line.cfg)
            if not key:
                self._report("Cloud speech has no OpenAI key; using the system voice.")
                return False
            base = _setting(line.cfg, "base_url")
            if callable(base):
                base = base("openai")
            base = base or os.environ.get("FREEFALL_OPENAI_BASE_URL") or "https://api.openai.com/v1"
            from .config import check_base_url
            check_base_url("openai", base)
            import httpx
            speed = round(2 ** ((line.rate - 0.5) * 2), 2)
            selected = line.voice if line.voice in CLOUD_VOICES else "alloy"
            payload = {"model": "gpt-4o-mini-tts", "input": line.text, "voice": selected,
                       "response_format": "pcm", "speed": speed}
            with httpx.Client(timeout=httpx.Timeout(5.0, read=5.0), follow_redirects=False) as client:
                with self._lock:
                    if not self._current(line.generation):
                        return played
                    self._http_client = client
                try:
                    with client.stream("POST", base.rstrip("/") + "/audio/speech",
                                       headers={"Authorization": "Bearer " + key}, json=payload) as response:
                        with self._lock:
                            if not self._current(line.generation):
                                return played
                            self._response = response
                        if not 200 <= response.status_code < 300:
                            self._report(f"Cloud speech failed: HTTP {response.status_code}; using system voice.")
                            return False
                        pending = b""
                        for chunk in response.iter_bytes(chunk_size=CLOUD_CHUNK_BYTES):
                            if not self._current(line.generation):
                                return played
                            pending += chunk
                            even = len(pending) - len(pending) % 2
                            if even:
                                if not self._enqueue_pcm(pending[:even], line.generation, wait=True):
                                    return played
                                played = True
                            pending = pending[even:]
                        if pending:
                            self._report("Cloud speech ended with an incomplete PCM16 sample.")
                finally:
                    with self._lock:
                        if self._http_client is client:
                            self._http_client = None
                            self._response = None
        except Exception as exc:
            if self._current(line.generation):
                # Exception strings can contain URLs, headers, and credentials.
                outcome = "stopped remaining speech" if played else "using system voice"
                self._report(f"Cloud speech failed ({type(exc).__name__}); {outcome}.")
        return played

    def _speech_main(self) -> None:
        system = None
        try:
            while True:
                with self._condition:
                    while not self._speech_pending and not self._closed:
                        self._condition.wait()
                    if self._closed:
                        return
                    line = self._speech_pending.popleft()
                if not self._current(line.generation):
                    continue
                played = self._cloud_speak(line) if line.engine == "openai" else False
                if played:
                    with self._condition:
                        while self._output_bytes and self._current(line.generation):
                            self._condition.wait(0.1)
                    continue
                if not self._current(line.generation):
                    continue
                try:
                    if system is None:
                        system = _SystemSpeaker()
                    # A cloud voice name must not be applied to SAPI on fallback.
                    local = _SpeechLine(line.text, "system", line.voice if line.engine == "system" else None,
                                        line.rate, line.cfg, line.generation)
                    with self._lock:
                        if not self._current(line.generation):
                            continue
                        self._speaker_busy = True
                    system.speak(local, lambda: self._current(line.generation))
                except Exception as exc:
                    hresult = getattr(exc, "hresult", None)
                    if isinstance(hresult, int):
                        detail = (f"COM error 0x{hresult & 0xFFFFFFFF:08X}; "
                                  "check the installed Windows voice and default audio device.")
                    else:
                        detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                    self._report(f"System speech unavailable: {detail}")
                finally:
                    with self._lock:
                        self._speaker_busy = False
                        self._mute_until = time.monotonic() + ECHO_TAIL_SECONDS
        finally:
            if system is not None:
                try:
                    system.close()
                except Exception:
                    self._report("System speech could not release its voice cleanly.")

    def interrupt(self) -> None:
        """Discard pending output immediately; SAPI purges within its 20 ms poll."""
        # Use the same lock order as device creation. A new-generation chunk
        # must never reopen a stream between invalidation and closing the old one.
        with self._output_io:
            with self._condition:
                self._generation += 1
                was_audible = self._speaker_busy or self._output_bytes > 0 or time.monotonic() < self._mute_until
                self._speech_pending.clear()
                self._output_pending.clear()
                self._output_bytes = 0
                self._mute_until = time.monotonic() + ECHO_TAIL_SECONDS if was_audible else 0.0
                response, client = self._response, self._http_client
                stream, self._output_stream = self._output_stream, None
                self._condition.notify_all()
            self._dispose_stream(stream)
        for resource in (response, client):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    pass

    def _dispose_stream(self, stream) -> None:
        if stream is None:
            return
        try:
            stream.abort()
        except Exception:
            pass
        try:
            stream.close()
        except Exception:
            self._report("An audio device could not close cleanly.")

    def close(self) -> None:
        """Release both devices and stop queued speech. Idempotent."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._input_generation += 1
            token = self._input_generation
            self._want_input = False
            self._input_pending.clear()
            self._input_scheduled = False
        self.interrupt()
        self._stop_input_device(token)
        thread = self._speech_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(1.0)
            if thread.is_alive():
                self._report("Speech is still closing its network request (five-second timeout).")

    @staticmethod
    def probe(*, open_devices: bool = False) -> dict[str, Any]:
        return probe(open_devices=open_devices)


def probe(*, open_devices: bool = False) -> dict[str, Any]:
    """Check default devices at the actual wire format, optionally open each.

    Default checks PortAudio format support without recording/playing. The
    explicit open_devices mode briefly opens and closes each device, reporting
    access errors as well; no audio is captured, played, or retained.
    """
    result: dict[str, Any] = {"sample_rate": SAMPLE_RATE, "channels": CHANNELS, "dtype": "int16",
                              "sounddevice": False, "input_available": False,
                              "output_available": False, "tested_open": open_devices}
    try:
        sd = _load_sounddevice()
    except RuntimeError as exc:
        result["error"] = str(exc)
        return result
    result["sounddevice"] = True
    for kind in ("input", "output"):
        stream = None
        try:
            device = sd.query_devices(kind=kind)
            result[f"{kind}_device"] = device["name"]
            getattr(sd, f"check_{kind}_settings")(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16")
            if open_devices:
                factory = sd.RawInputStream if kind == "input" else sd.RawOutputStream
                stream = factory(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16",
                                 blocksize=BLOCK_FRAMES)
            result[f"{kind}_available"] = True
        except Exception as exc:
            result[f"{kind}_error"] = f"24 kHz mono PCM16 device check failed: {str(exc) or type(exc).__name__}"
        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    result[f"{kind}_available"] = False
                    result[f"{kind}_error"] = "Device did not close cleanly after probe."
    return result
