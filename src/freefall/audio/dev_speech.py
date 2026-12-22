"""Optional, local GigaAM-Dev GGUF recognition through transcribe.cpp."""

import asyncio
import hashlib
import os
import threading
from array import array
from importlib.util import find_spec
from pathlib import Path

from .sources import resample

WEIGHTS = {
    "dev": ("GigaAM-Dev-Q8_0.gguf", "058bf20a7e3ad2184b25178aa4ec00fcaf6f7622d4563641521d0e98f6b7448b"),
    "dev-10k": ("GigaAM-Dev-10K-Q8_0.gguf", "357dd506d0b4420600d8167e0beccdfceadc522a018622a406a3a03d9d22cc85"),
}

# One loaded model per (path, digest), so a recognizer is reused across the
# recordings of a Freefall session instead of decoding its weights again on
# every request. Each call still opens its own native decode session.
_MODELS: dict[tuple[str, str], tuple[object, threading.Lock]] = {}
_MODELS_LOCK = threading.Lock()


class DevSpeech:
    def __init__(self, variant: str):
        if variant not in WEIGHTS:
            raise ValueError("choose gigaam-gguf:dev or gigaam-gguf:dev-10k")
        self.name = "gigaam-gguf:" + variant
        filename, self.digest = WEIGHTS[variant]
        self.path = Path(os.getenv("FREEFALL_GGUF_DIR", "~/.freefall/models/gigaam-dev")).expanduser() / filename
        if not self.path.is_file():
            raise ValueError(f"missing {filename}, check FREEFALL_GGUF_DIR")
        if find_spec("transcribe_cpp") is None:
            raise ValueError("install the gigaam-gguf extra")

    async def transcribe(self, pcm: bytes, rate: int) -> str:
        if type(rate) is not int or not 8000 <= rate <= 192000 or len(pcm) % 2:
            raise ValueError("expected 8–192 kHz mono PCM16")
        return await asyncio.to_thread(self._decode, pcm, rate) if pcm else ""

    def _model_and_lock(self) -> tuple[object, threading.Lock]:
        key = (str(self.path), self.digest)
        with _MODELS_LOCK:
            entry = _MODELS.get(key)
            if entry is None:
                with self.path.open("rb") as source:
                    if hashlib.file_digest(source, "sha256").hexdigest() != self.digest:
                        raise ValueError("unexpected GigaAM-Dev weights (SHA256)")
                import transcribe_cpp

                entry = (transcribe_cpp.Model(str(self.path), backend="cpu"), threading.Lock())
                _MODELS[key] = entry
            return entry

    def _decode(self, pcm: bytes, rate: int) -> str:
        model, lock = self._model_and_lock()
        # Keep the native call serialized even when the awaiting partial is cancelled.
        with lock:
            samples = array("h", resample(pcm, rate, 16000))
            audio = array("f", (sample / 32768 for sample in samples))
            with model.session(n_threads=4) as session:
                return session.run(audio).text.strip()
