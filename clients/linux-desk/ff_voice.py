"""Text to a WAV file with Kokoro-82M (Apache-2.0, local, CPU). Runs in its own venv: see install-assistant.sh."""

from __future__ import annotations

import argparse
import wave
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", type=Path, required=True)
    ap.add_argument("--voice", default="bf_emma")
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("-w", "--wav", required=True)
    ap.add_argument("text")
    a = ap.parse_args()
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 6
    model = ort.InferenceSession(str(a.home / "kokoro-v1.0.onnx"), opts, providers=["CPUExecutionProvider"])
    audio, rate = Kokoro.from_session(model, str(a.home / "voices-v1.0.bin")).create(
        a.text, voice=a.voice, speed=min(2.0, max(0.5, a.speed)), lang="en-us" if a.voice.startswith("a") else "en-gb"
    )
    audio = audio * min(1.0, 0.95 / max(float(abs(audio).max()), 1e-6))  # some voices overshoot and would crackle
    with wave.open(a.wav, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((audio * 32767).astype("<i2").tobytes())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
