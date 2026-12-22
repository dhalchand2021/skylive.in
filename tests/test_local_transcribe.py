import json
import pytest
from freefall.audio import local_speech, write_wav
from freefall.cli import main


def test_local_file_uses_only_selected_runtime(tmp_path, monkeypatch, capsys):
    path = tmp_path / "request.wav"
    pcm = b"\x00\x20" * 8000
    write_wav(path, pcm, 8000)
    calls = []

    def recognize(spec, data, rate, language):
        calls.append((spec, data, rate, language))
        return "Hello!"

    monkeypatch.setattr(local_speech, "_run", recognize)
    assert main(["transcribe", str(path), "--model", "parakeet:v3", "--json"]) == 0
    assert calls == [("parakeet:v3", pcm, 8000, "")]
    assert json.loads(capsys.readouterr().out) == {"model": "parakeet:v3", "duration_ms": 1000, "text": "Hello!"}


def test_no_cloud_fallback_for_missing_runtime(tmp_path, monkeypatch, capsys):
    path = tmp_path / "request.wav"
    write_wav(path, bytes(32000), 16000)
    monkeypatch.setattr(local_speech, "problem", lambda spec: "missing local model")
    monkeypatch.setattr(local_speech, "_model", None)
    assert main(["transcribe", str(path), "--model", "parakeet:v3"]) == 1
    out, err = capsys.readouterr()
    assert not out and "missing local model" in err
    with pytest.raises(SystemExit):
        main(["transcribe", str(path), "--model", "openai:whisper-1"])


def test_invalid_audio_never_calls_model(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(local_speech, "_run", lambda *_: pytest.fail("unexpected inference"))
    path = tmp_path / "bad.wav"
    path.write_bytes(b"not audio")
    assert main(["transcribe", str(path), "--model", "parakeet:v3"]) == 1
    assert "WAV" in capsys.readouterr().err


def test_long_recording_rejected_before_loading(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(local_speech, "_run", lambda *_: pytest.fail("unexpected inference"))
    path = tmp_path / "long.wav"
    write_wav(path, bytes(31 * 16000), 8000)
    assert main(["transcribe", str(path), "--model", "whisper:small"]) == 1
    assert "30 seconds" in capsys.readouterr().err
