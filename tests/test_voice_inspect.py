import json
from freefall.audio.sources import write_wav
from freefall.cli import main


def test_voice_inspect_separates_utterances_and_marks_eof(tmp_path, capsys):
    path = tmp_path / "test.wav"
    loud = b"\x00\x30" * 4800
    write_wav(path, loud + b"\x00\x00" * 14400 + loud, 16000)
    assert main(["voice-inspect", str(path)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["duration_ms"] == 1500
    assert report["rate_hz"] == 16000
    first, last = report["utterances"]
    assert first["detected_ms"] == 90
    assert 300 < first["end_ms"] < 1200
    assert not first["flushed"]
    assert last["flushed"] and last["end_ms"] == 1500
    assert last["detected_ms"] > first["end_ms"]


def test_silence_is_not_bad_audio(tmp_path, capsys):
    path = tmp_path / "quiet.wav"
    write_wav(path, bytes(16000), 8000)
    assert main(["voice-inspect", str(path)]) == 0
    assert json.loads(capsys.readouterr().out)["utterances"] == []
    path.write_bytes(b"bad file")
    assert main(["voice-inspect", str(path)]) == 1
    out, err = capsys.readouterr()
    assert not out and "WAV" in err
