"""NVIDIA Nemotron 3.5 ASR through ONNX Runtime GenAI.

The official ONNX export is a streaming FastConformer-RNNT model. GenAI owns
its cache-aware encoder/decoder loop; this module only feeds it 16 kHz PCM and
selects the language prompt. The model and its files are pinned in
``local_speech.MODELS`` and verified before this class is loaded.
"""

from __future__ import annotations

import json

from .local_speech import RATE

# IDs from the official onnxruntime-genai nemotron_speech example (rel-0.20.0).
# ``auto`` is the model's own language detection prompt. Unknown codes keep
# that behavior instead of making an otherwise valid utterance fail.
LANG_IDS = {
    "en": 0,
    "es": 3,
    "zh": 4,
    "hi": 6,
    "ar": 7,
    "fr": 8,
    "de": 9,
    "ja": 10,
    "ru": 11,
    "pt-br": 12,
    "pt": 13,
    "ko": 14,
    "it": 15,
    "nl": 16,
    "pl": 17,
    "tr": 18,
    "uk": 19,
    "ro": 20,
    "el": 21,
    "cs": 22,
    "hu": 23,
    "sv": 24,
    "da": 25,
    "fi": 26,
    "sk": 28,
    "hr": 29,
    "bg": 30,
    "lt": 31,
    "th": 32,
    "vi": 33,
    "et": 60,
    "lv": 61,
    "sl": 62,
    "he": 64,
    "auto": 101,
}
AUTO_LANG_ID = LANG_IDS["auto"]


class NemotronModel:
    """A loaded Nemotron model; one transcription at a time via local_speech's lock."""

    def __init__(self, spec: str):
        from .local_speech import MODELS, model_dir

        if MODELS[spec].engine != "genai":
            raise ValueError(f"{spec} is not a GenAI speech model")
        import numpy as np
        import onnxruntime_genai as og

        self.np = np
        self.og = og
        self.spec = spec
        folder = model_dir(spec)
        config = og.Config(str(folder))
        config.clear_providers()
        config.append_provider("cpu")
        self.runtime = og.Model(config)
        with (folder / "genai_config.json").open(encoding="utf-8") as f:
            settings = json.load(f)["model"]
        self.chunk_samples = int(settings["chunk_samples"])
        if int(settings["sample_rate"]) != RATE:
            raise ValueError(f"Nemotron expects {settings['sample_rate']} Hz, not {RATE} Hz")

    def _wave(self, pcm: bytes, rate: int):
        np = self.np
        wave = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768
        if rate != RATE and len(wave):
            at = np.arange(int(len(wave) * RATE / rate)) * rate / RATE
            wave = np.interp(at, np.arange(len(wave)), wave).astype(np.float32)
        return wave

    @staticmethod
    def _decode(generator, postprocessor) -> str:
        parts = []
        while not generator.is_done():
            generator.generate_next_token()
            postprocessor.process_next()
            for result in postprocessor.get_next_results():
                parts.append(result.text)
        return "".join(parts)

    def transcribe(self, pcm: bytes, rate: int, language_hint: str = "") -> str:
        wave = self._wave(pcm, rate)
        if len(wave) < RATE // 10:
            return ""

        # StreamingProcessor and Generator hold per-utterance state. The
        # loaded Model is shared, but each request gets a fresh stream.
        processor = self.og.StreamingProcessor(self.runtime)
        processor.set_option("use_vad", "false")
        generator = self.og.Generator(self.runtime, self.og.GeneratorParams(self.runtime))
        postprocessor = self.og.ASRPostProcessor(generator)
        hint = (language_hint or "").strip().lower().replace("_", "-")
        lang_id = LANG_IDS.get(hint, LANG_IDS.get(hint.split("-", 1)[0], AUTO_LANG_ID))
        generator.set_runtime_option("lang_id", str(lang_id))

        parts = []
        for start in range(0, len(wave), self.chunk_samples):
            inputs = processor.process(wave[start : start + self.chunk_samples])
            if inputs is not None:
                generator.set_inputs(inputs)
                parts.append(self._decode(generator, postprocessor))
        inputs = processor.flush()
        if inputs is not None:
            generator.set_inputs(inputs)
            parts.append(self._decode(generator, postprocessor))
        postprocessor.finalize()
        for result in postprocessor.get_next_results():
            parts.append(result.text)
        return "".join(parts).strip()
