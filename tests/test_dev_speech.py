import asyncio
import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from freefall.audio import dev_speech
from freefall.audio.stt import make_stt, voice_stays_local
from freefall.cli import voice_check
from freefall.config import Config


@pytest.mark.parametrize("variant", ["dev", "dev-10k"])
def test_local_gguf(tmp_path, monkeypatch, variant):
    cfg = Config(stt="gigaam-gguf:" + variant)
    monkeypatch.setenv("FREEFALL_GGUF_DIR", str(tmp_path))
    monkeypatch.setattr(dev_speech, "find_spec", lambda _: True)
    assert voice_stays_local(cfg)
    assert "missing" in voice_check(cfg)[1]
    filename, _ = dev_speech.WEIGHTS[variant]
    (tmp_path / filename).write_bytes(b"fixture")
    factory = MagicMock()
    session = factory.return_value.session.return_value.__enter__.return_value
    session.run.return_value.text = " GitHub Actions "
    monkeypatch.setitem(sys.modules, "transcribe_cpp", SimpleNamespace(Model=factory))
    stt = make_stt(cfg.stt, cfg)
    assert not asyncio.run(stt.transcribe(b"", 16000))
    with pytest.raises(ValueError, match="SHA256"):
        asyncio.run(stt.transcribe(bytes(480), 24000))
    factory.assert_not_called()
    stt.digest = hashlib.sha256(b"fixture").hexdigest()
    for rate in (16000, 24000):
        assert asyncio.run(stt.transcribe(b"\x00\x40" * (rate // 100), rate)) == "GitHub Actions"
        assert list(session.run.call_args.args[0]) == [0.5] * 160
    factory.assert_called_once()
    with pytest.raises(ValueError, match="PCM16"):
        asyncio.run(stt.transcribe(b"x", 16000))


def test_unrecognized_gguf_variant_is_not_a_path():
    with pytest.raises(ValueError, match="choose"):
        make_stt("gigaam-gguf:../other", Config())


def test_recognizer_model_is_reused_across_recordings(tmp_path, monkeypatch):
    cfg = Config(stt="gigaam-gguf:dev")
    monkeypatch.setenv("FREEFALL_GGUF_DIR", str(tmp_path))
    monkeypatch.setattr(dev_speech, "find_spec", lambda _: True)
    filename, _ = dev_speech.WEIGHTS["dev"]
    (tmp_path / filename).write_bytes(b"fixture")
    factory = MagicMock()
    session = factory.return_value.session.return_value.__enter__.return_value
    session.run.return_value.text = "GitHub Actions"
    monkeypatch.setitem(sys.modules, "transcribe_cpp", SimpleNamespace(Model=factory))
    stt = make_stt(cfg.stt, cfg)
    stt.digest = hashlib.sha256(b"fixture").hexdigest()
    first = asyncio.run(stt.transcribe(b"\x00\x40" * 160, 16000))
    second = asyncio.run(stt.transcribe(b"\x00\x40" * 160, 16000))
    assert first == second == "GitHub Actions"
    # The native model is decoded once and reused on the next recording.
    factory.assert_called_once()
