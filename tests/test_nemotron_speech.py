"""Nemotron's catalog, language prompt and streaming contract, offline."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

from freefall.audio import local_speech
from freefall.audio.nemotron import LANG_IDS, NemotronModel
from freefall.audio.stt import make_stt, voice_stays_local
from freefall.config import Config

SPEC = "nemotron-asr:3.5"


def test_nemotron_is_a_local_multilingual_model_with_italian():
    model = local_speech.MODELS[SPEC]
    assert model.engine == "genai" and model.kind == "nemotron_speech"
    assert LANG_IDS["it"] == 15 and LANG_IDS["pt-br"] == 12
    stt = make_stt(SPEC, Config(stt=SPEC, stt_language="it"))
    assert stt.name == SPEC and stt.language_hint == "it"
    assert make_stt(SPEC, Config(stt_language="pt-BR")).language_hint == "pt-BR"
    assert voice_stays_local(Config(stt=SPEC))


def test_genai_runtime_is_checked_only_for_nemotron(monkeypatch):
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)

    class Installed:
        def read_text(self, _name):
            return "uv"

    monkeypatch.setattr(local_speech.importlib.metadata, "distribution", lambda _name: Installed())
    assert local_speech.model_runtime_available("parakeet:v3")
    assert local_speech.model_runtime_available(SPEC)

    def missing(name):
        raise local_speech.importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(local_speech.importlib.metadata, "distribution", missing)
    assert local_speech.model_runtime_available("parakeet:v3")
    assert not local_speech.model_runtime_available(SPEC)


def test_run_loads_the_genai_engine(monkeypatch):
    from freefall.audio import nemotron

    loaded = MagicMock()
    loaded.spec = SPEC
    monkeypatch.setattr(nemotron, "NemotronModel", lambda _spec: loaded)
    monkeypatch.setattr(local_speech, "problem", lambda _spec: None)
    monkeypatch.setattr(local_speech, "_model", None)
    assert local_speech._run(SPEC, None) == ""
    assert local_speech._model is loaded


def test_nemotron_loads_genai_config_on_cpu(tmp_path, monkeypatch):
    (tmp_path / "genai_config.json").write_text(
        '{"model": {"chunk_samples": 8960, "sample_rate": 16000}}', encoding="utf-8"
    )
    numpy = MagicMock()
    og = MagicMock()
    monkeypatch.setitem(sys.modules, "numpy", numpy)
    monkeypatch.setitem(sys.modules, "onnxruntime_genai", og)
    monkeypatch.setattr(local_speech, "model_dir", lambda _spec: tmp_path)

    model = NemotronModel(SPEC)
    config = og.Config.return_value
    config.clear_providers.assert_called_once_with()
    config.append_provider.assert_called_once_with("cpu")
    og.Model.assert_called_once_with(config)
    assert model.chunk_samples == 8_960

    wave = model.np.frombuffer.return_value.astype.return_value.__truediv__.return_value
    wave.__len__.return_value = 10
    assert model.transcribe(b"\0\0" * 10, local_speech.RATE) == ""
    model.og.StreamingProcessor.assert_not_called()


def test_nemotron_feeds_chunks_and_selects_the_language_prompt():
    model = NemotronModel.__new__(NemotronModel)
    model.spec = SPEC
    model.np = MagicMock()
    wave = model.np.frombuffer.return_value.astype.return_value.__truediv__.return_value
    wave.__len__.return_value = 17_920
    model.og = MagicMock()
    model.runtime = object()
    model.chunk_samples = 8_960

    processor = model.og.StreamingProcessor.return_value
    processor.process.return_value = object()
    processor.flush.return_value = object()
    generator = model.og.Generator.return_value
    generator.is_done.side_effect = [False, True, False, True, False, True]
    postprocessor = model.og.ASRPostProcessor.return_value
    postprocessor.get_next_results.side_effect = [
        [SimpleNamespace(text="ciao")],
        [SimpleNamespace(text="ciao")],
        [SimpleNamespace(text="ciao")],
        [SimpleNamespace(text="!")],
    ]

    assert model.transcribe(b"\0\0" * 17_920, local_speech.RATE, "it") == "ciaociaociao!"
    generator.set_runtime_option.assert_called_once_with("lang_id", "15")
    assert processor.process.call_count == 2
    processor.flush.assert_called_once_with()
    postprocessor.finalize.assert_called_once_with()
