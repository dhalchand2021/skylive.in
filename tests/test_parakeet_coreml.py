"""Offline integration of parakeet:coreml with the existing local speech path."""

import asyncio
import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from freefall.audio import coreml_worker, local_speech
from freefall.audio.local_speech import COREML, DEFAULT, LocalSpeechError
from freefall.audio.stt import make_stt, voice_stays_local
from freefall.config import Config
from freefall.safety.egress import stt_is_local
from freefall.server.session import Session

PCM = b"\x00\x10" * 2400
RATE = 24_000


@pytest.fixture
def native(tmp_path, monkeypatch):
    helper = tmp_path / ".venv/bin/freefall-parakeet"
    helper.parent.mkdir(parents=True)
    helper.touch(mode=0o700)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "executable", str(helper.with_name("python")))
    monkeypatch.setattr(local_speech, "platform", SimpleNamespace(machine=lambda: "arm64", mac_ver=lambda: ("14.0",)))
    monkeypatch.setattr(local_speech, "python_supported", lambda: True)
    monkeypatch.setattr(local_speech, "runtime_available", lambda: False)
    monkeypatch.setattr(local_speech, "_model", None)

    folder = tmp_path / "external model"
    monkeypatch.setenv("FREEFALL_PARAKEET_COREML_DIR", str(folder))
    names = [line.split()[1] for line in local_speech._COREML_HASHES.read_text().splitlines()]
    assert len(set(names)) == len(names) == 20
    manifest = tmp_path / "parakeet_coreml.sha256"
    manifest.write_text("".join(f"{hashlib.sha256(b'ok').hexdigest()}  {name}\n" for name in names))
    monkeypatch.setattr(local_speech, "_COREML_HASHES", manifest)
    for name in names:
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"ok")

    start = Mock()
    start.return_value.transcribe.return_value = " native "
    monkeypatch.setattr(coreml_worker, "Worker", start)
    model = Mock()
    model.return_value.spec = DEFAULT
    model.return_value.transcribe.return_value = "cpu"
    monkeypatch.setattr(local_speech, "Model", model)
    return SimpleNamespace(helper=helper, folder=folder, start=start, worker=start.return_value, model=model)


@pytest.fixture
def fallback(native, monkeypatch):
    monkeypatch.setattr(local_speech, "runtime_available", lambda: True)
    monkeypatch.setattr(local_speech, "installed", lambda spec: spec == DEFAULT)
    return native


def test_native_is_explicit_local_and_reused_without_onnx(native):
    cfg = Config(stt=COREML)
    assert voice_stays_local(cfg) and stt_is_local(COREML, cfg)
    assert DEFAULT == "parakeet:v3" and COREML not in local_speech.MODELS and local_speech.downloaded() is None
    engine = make_stt(COREML, cfg)
    asyncio.run(engine.warm())
    native.start.assert_called_once_with(native.helper, native.folder)
    (native.folder / "parakeet_v3_vocab.json").unlink()  # no file access on a warm request
    assert asyncio.run(engine.transcribe(PCM, RATE)) == "native"
    native.worker.transcribe.return_value = ""
    assert asyncio.run(make_stt(COREML, cfg).transcribe(PCM, RATE)) == ""
    native.start.assert_called_once()
    native.model.assert_not_called()


def test_bundled_brain_finds_its_own_helper(native, tmp_path, monkeypatch):
    contents = tmp_path / "Freefall.app/Contents"
    helper = contents / "MacOS/freefall-parakeet"
    helper.parent.mkdir(parents=True)
    native.helper.replace(helper)
    monkeypatch.setattr(local_speech.sys, "executable", str(contents / "Resources/brain/python/bin/python3"))
    local_speech._run(COREML, None)
    native.start.assert_called_once_with(helper, native.folder)


def test_missing_helper_ignores_path_and_reports_both_problems(native, monkeypatch):
    monkeypatch.setenv("PATH", str(native.helper.parent))
    monkeypatch.setattr(local_speech.sys, "executable", str(native.folder / "python"))
    with pytest.raises(LocalSpeechError, match="make parakeet-coreml.*local-stt"):
        local_speech._run(COREML, PCM, RATE)
    native.start.assert_not_called()


@pytest.mark.parametrize("machine,version", [("x86_64", "14.0"), ("arm64", "13.6")])
def test_unsupported_mac_uses_installed_onnx(fallback, monkeypatch, machine, version):
    monkeypatch.setattr(local_speech.platform, "machine", lambda: machine)
    monkeypatch.setattr(local_speech.platform, "mac_ver", lambda: (version,))
    assert "Apple silicon" in local_speech.coreml_problem() and local_speech.problem(COREML) is None
    assert local_speech._run(COREML, PCM, RATE) == "cpu"
    fallback.start.assert_not_called()


def test_same_size_wrong_hash_never_reaches_worker_or_writes_cache(fallback):
    path = fallback.folder / "parakeet_v3_vocab.json"
    path.write_bytes(b"no")
    assert local_speech.coreml_problem(verify=True)
    local_speech._run(COREML, None)
    assert local_speech._run(COREML, PCM, RATE) == "cpu"
    assert path.read_bytes() == b"no"
    fallback.start.assert_not_called()
    fallback.model.assert_called_once_with(DEFAULT)


@pytest.mark.parametrize("pcm,rate", [(PCM * 150 + b"ab", RATE), (PCM, 16_000), (PCM + b"x", RATE), (PCM[:-2], RATE)])
def test_unsupported_audio_retains_all_bytes_and_keeps_worker(fallback, pcm, rate):
    assert local_speech._run(COREML, pcm, rate, "fr") == "cpu"
    fallback.model.return_value.transcribe.assert_called_once_with(pcm, rate, "fr")
    assert local_speech._run(COREML, PCM, RATE) == "native"
    fallback.worker.transcribe.assert_called_once_with(PCM)
    fallback.worker.close.assert_not_called()
    assert local_speech._run(DEFAULT, PCM, RATE) == "cpu"
    fallback.worker.close.assert_called_once()


@pytest.mark.parametrize("failure", ["launch", "transcribe"])
def test_worker_failure_retries_same_clip_locally_and_stays_on_onnx(fallback, capsys, failure):
    target = fallback.start if failure == "launch" else fallback.worker.transcribe
    target.side_effect = coreml_worker.WorkerError("private details")
    for clip in (PCM, PCM * 2):
        assert local_speech._run(COREML, clip, RATE) == "cpu"
    target.assert_called_once()
    fallback.model.assert_called_once_with(DEFAULT)
    assert fallback.model.return_value.transcribe.call_args_list == [call(PCM, RATE, ""), call(PCM * 2, RATE, "")]
    log = capsys.readouterr().err
    assert log.count(DEFAULT) == 1 and "private details" not in log


def test_session_can_try_another_installed_model_after_both_parakeet_paths_fail(fallback, monkeypatch):
    fallback.worker.transcribe.side_effect = coreml_worker.WorkerError()
    fallback.model.return_value.transcribe.side_effect = RuntimeError()
    with pytest.raises(LocalSpeechError):
        local_speech._run(COREML, PCM, RATE)
    assert local_speech.downloaded(exclude=COREML) is None
    monkeypatch.setattr(local_speech, "installed", lambda spec: spec in (DEFAULT, "whisper:small"))
    assert local_speech.downloaded(exclude=COREML) == "whisper:small"


@pytest.fixture
def canary_only(fallback, monkeypatch):
    canary = "canary:180m-flash"
    monkeypatch.setattr(local_speech, "installed", lambda spec: spec == canary)
    fallback.model.return_value.spec = canary
    fallback.model.return_value.transcribe.return_value = "canary"
    return fallback


@pytest.mark.parametrize("failure", ["launch", "transcribe"])
def test_session_fallback_to_canary_does_not_restart_a_failed_helper(canary_only, failure):
    canary = canary_only.model.return_value.spec
    target = canary_only.start if failure == "launch" else canary_only.worker.transcribe
    target.side_effect = coreml_worker.WorkerError()

    async def run():
        session = Session(Config(stt=COREML, stt_language="fr", provider="fake:demo", decider="local"))
        try:
            assert await session.transcribe(PCM) == "canary"
            target.side_effect = None  # a retry would now succeed
            assert await session.transcribe(PCM * 2) == "canary"
            canary_only.start.assert_called_once()
            canary_only.model.assert_called_once_with(canary)
            assert canary_only.model.return_value.transcribe.call_args_list == [
                call(PCM, RATE, "fr"),
                call(PCM * 2, RATE, "fr"),
            ]

            # Explicitly choosing another model and switching back permits a retry.
            session.cfg.stt = canary
            assert await session.transcribe(PCM) == "canary"
            session.cfg.stt = COREML
            assert await session.transcribe(PCM) == "native"
            assert canary_only.start.call_count == 2
        finally:
            await session.close()

    asyncio.run(run())


def test_session_fallback_for_long_audio_keeps_the_healthy_helper(canary_only):
    async def run():
        session = Session(Config(stt=COREML, provider="fake:demo", decider="local"))
        try:
            long_clip = PCM * 151
            assert await session.transcribe(long_clip) == "canary"
            canary_only.model.return_value.transcribe.assert_called_once_with(long_clip, RATE, "")
            assert await session.transcribe(PCM) == "native"
            canary_only.start.assert_called_once()
            canary_only.worker.transcribe.assert_called_once_with(PCM)
        finally:
            await session.close()

    asyncio.run(run())


def test_failure_without_local_fallback_gives_actionable_error(native):
    native.worker.transcribe.side_effect = coreml_worker.WorkerError("private details")
    with pytest.raises(LocalSpeechError, match="helper failed.*local-stt"):
        local_speech._run(COREML, PCM, RATE)
    native.worker.close.assert_called_once()
    native.model.assert_not_called()


def test_native_does_not_advise_deleting_a_working_python_when_onnx_lacks_wheels(native, monkeypatch):
    monkeypatch.setattr(local_speech, "python_supported", lambda: False)
    with pytest.raises(LocalSpeechError, match="ONNX fallback") as exc:
        local_speech._run(COREML, PCM, 16_000)
    assert "delete" not in str(exc.value)
    assert local_speech._run(COREML, PCM, RATE) == "native"


def test_worker_failure_is_reported_even_after_an_unsupported_clip(fallback, capsys):
    assert local_speech._run(COREML, PCM, 16_000) == "cpu"
    assert "24 kHz" in capsys.readouterr().err
    fallback.worker.transcribe.side_effect = coreml_worker.WorkerError()
    assert local_speech._run(COREML, PCM, RATE) == "cpu"
    assert "helper failed" in capsys.readouterr().err
    fallback.model.assert_called_once_with(DEFAULT)


def test_failed_fallback_keeps_diagnostics_local_and_sanitized(fallback):
    fallback.model.side_effect = RuntimeError("private model path")
    with pytest.raises(LocalSpeechError, match="Check the local parakeet:v3") as error:
        local_speech._run(COREML, PCM, 16_000)
    assert "private" not in error.value.detail
    assert local_speech._run(COREML, PCM, RATE) == "native"
