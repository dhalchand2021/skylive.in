import asyncio
import gzip
import subprocess

from freefall.audio import local_speech
from freefall.audio.stt import make_stt, voice_stays_local
from freefall.cli import build_parser
from freefall.config import Config


def test_tinyasr_is_a_selectable_local_model():
    spec = "tinyasr:en-es-it-pt"
    assert build_parser().parse_args(["speech-model", "install", spec]).model == spec
    assert voice_stays_local(Config(stt=spec))


def test_tinyasr_transcribes_pcm_with_the_local_helper(tmp_path, monkeypatch):
    spec = "tinyasr:en-es-it-pt"
    helper = tmp_path / "freefall-tinyasr"
    monkeypatch.setattr(local_speech, "tinyasr_helper", lambda: helper)
    monkeypatch.setattr(local_speech, "model_dir", lambda _: tmp_path)
    monkeypatch.setattr(local_speech, "installed", lambda _: True)
    monkeypatch.setattr(local_speech, "_model", None)
    helper.touch(mode=0o700)
    for name in local_speech.MODELS[spec].files:
        (tmp_path / name).write_bytes(gzip.compress(b"weights"))

    def run(args, **kwargs):
        executable, model, vad, rate, language = args
        assert executable == helper
        assert model.read_bytes() == vad.read_bytes() == b"weights"
        assert (rate, language) == ("16000", "it")
        assert kwargs["input"] == bytes(3200)
        assert kwargs["timeout"] > 0
        assert kwargs["check"]
        assert not kwargs.get("shell")
        return subprocess.CompletedProcess(args, 0, stdout="Ciao!\n".encode())

    monkeypatch.setattr(subprocess, "run", run)
    stt = make_stt(spec, Config(stt=spec, stt_language="it"))
    assert asyncio.run(stt.transcribe(bytes(3200), 16000)) == "Ciao!"
