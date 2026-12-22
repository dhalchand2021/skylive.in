"""`command:` speech-to-text (#1598): the user's own speech app as the engine."""

import asyncio
import os
import stat
import wave

import pytest

from freefall.audio.stt import COMMAND_VENDOR, CommandTranscription, make_stt, voice_stays_local
from freefall.config import Config

PCM = b"\x00\x01" * 4000  # ~0.25 s of 16 kHz mono noise
RATE = 16000


def sh_script(tmp_path, body: str) -> str:
    p = tmp_path / "stt.sh"
    p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


def run(coro):
    return asyncio.run(coro)


def test_transcript_comes_back_from_the_output_file(tmp_path):
    script = sh_script(tmp_path, 'cat "$1" > /dev/null; printf "hello there\\n" > "$2"')
    stt = CommandTranscription(f"{script} {{input}} {{output}}")
    assert run(stt.transcribe(PCM, RATE)) == "hello there"


def test_stdout_is_the_transcript_without_an_output_placeholder(tmp_path):
    script = sh_script(tmp_path, "echo typed words")
    stt = CommandTranscription(f"{script} {{input}}")
    assert run(stt.transcribe(PCM, RATE)) == "typed words"


def test_the_input_is_a_real_16khz_mono_wav(tmp_path):
    check = tmp_path / "check.py"
    check.write_text(
        "import sys, wave\n"
        "w = wave.open(sys.argv[1], 'rb')\n"
        "assert w.getnchannels() == 1 and w.getsampwidth() == 2 and w.getframerate() == 16000\n"
        "print('ok')\n",
        encoding="utf-8",
    )
    script = sh_script(tmp_path, f'python3 {check} "$1"')
    stt = CommandTranscription(f"{script} {{input}}")
    assert run(stt.transcribe(PCM, RATE)) == "ok"


def test_env_carries_the_paths_too(tmp_path):
    script = sh_script(tmp_path, 'test -f "$FREEFALL_STT_INPUT" && echo "$FREEFALL_STT_INPUT"')
    stt = CommandTranscription(f"{script}")
    out = run(stt.transcribe(PCM, RATE))
    assert "freefall-stt-" in out and out.endswith("in.wav")


def test_a_nonzero_exit_is_a_named_error(tmp_path):
    script = sh_script(tmp_path, "echo some reason >&2; exit 3")
    stt = CommandTranscription(f"{script} {{input}}")
    with pytest.raises(RuntimeError, match="exited 3"):
        run(stt.transcribe(PCM, RATE))


def test_a_missing_program_is_a_named_error():
    stt = CommandTranscription("definitely-not-a-real-ff-binary {input}")
    with pytest.raises(RuntimeError, match="not found"):
        run(stt.transcribe(PCM, RATE))


def test_a_slow_command_times_out(tmp_path, monkeypatch):
    monkeypatch.setattr(CommandTranscription, "TIMEOUT_S", 0.3)
    script = sh_script(tmp_path, "sleep 5")
    stt = CommandTranscription(f"{script} {{input}}")
    with pytest.raises(RuntimeError, match="timed out"):
        run(stt.transcribe(PCM, RATE))


def test_an_empty_template_is_refused():
    with pytest.raises(RuntimeError, match="empty template"):
        run(CommandTranscription("  ").transcribe(PCM, RATE))


def test_make_stt_routes_the_command_vendor():
    stt = make_stt("command:fv-stt {input} --clean", Config(provider="fake:x", stt="x"))
    assert isinstance(stt, CommandTranscription) and stt.template == "fv-stt {input} --clean"
    assert stt.name == "command" and not stt.key_missing


def test_command_stt_counts_as_local_for_the_live_gate():
    cfg = Config(provider="fake:x", stt=f"{COMMAND_VENDOR}:my-stt {{input}}")
    assert voice_stays_local(cfg)
    assert not voice_stays_local(Config(provider="fake:x", stt="openai:x"))
