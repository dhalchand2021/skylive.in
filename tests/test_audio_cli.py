import array
import asyncio
import json
import math
import os

import pytest

from freefall.audio import EnergyVAD, FakeSTT, VoicePipeline, read_wav, write_wav
from freefall.audio.sources import resample, wav_chunks
from freefall.cli import build_parser, main
from freefall.decide.fake import FakeDecider

RATE = 16000


def tone(seconds, amp=8000, freq=220):
    n = int(RATE * seconds)
    return array.array("h", (int(amp * math.sin(2 * math.pi * freq * i / RATE)) for i in range(n))).tobytes()


def silence(seconds):
    return b"\x00\x00" * int(RATE * seconds)


def test_vad_finds_one_utterance():
    vad = EnergyVAD(rate=RATE)
    pcm = silence(0.5) + tone(1.0) + silence(1.0)
    events = []
    step = RATE * 30 // 1000 * 2
    for i in range(0, len(pcm), step):
        events += vad.feed(pcm[i : i + step])
    kinds = [e.kind for e in events if e.kind != "speech"]
    assert kinds == ["start", "end"]
    end = [e for e in events if e.kind == "end"][0]
    assert 0.9 < len(end.pcm) / 2 / RATE < 2.0


def test_vad_wav_hangover_uses_actual_samples(tmp_path):
    rate = 22050
    chunk = rate * 30 // 1000  # 661 samples, slightly less than 30 ms
    path = tmp_path / "speech.wav"
    write_wav(path, b"\x00\x20" * (4 * chunk) + bytes(2 * 17 * chunk), rate)
    vad = EnergyVAD(rate=rate)

    async def boundaries():
        events = []
        async for pcm, _ in wav_chunks(path, realtime=False):
            events.extend((e.kind, e.t) for e in vad.feed(pcm) if e.kind != "speech")
        return events

    # Three chunks fall short of 90 ms, but 17 silent chunks exceed 500 ms.
    assert asyncio.run(boundaries()) == [("start", 4 * chunk / rate), ("end", 21 * chunk / rate)]


def test_vad_counts_partial_milliseconds_at_thresholds():
    rate = 44100
    vad = EnergyVAD(rate=rate)
    voiced = b"\x00\x20"
    assert not vad.feed(voiced * 3968)  # One sample short of 90 ms.
    (start,) = vad.feed(voiced)
    assert (start.kind, start.t) == ("start", 0.09)
    (speech,) = vad.feed(bytes(2 * 22049))  # One sample short of 500 ms.
    assert speech.kind == "speech"
    assert [(e.kind, e.t) for e in vad.feed(bytes(2))] == [("speech", 0.59), ("end", 0.59)]


def test_vad_flush_timestamp_includes_idle_samples():
    vad = EnergyVAD(rate=RATE)
    for _ in range(1000):
        vad.feed(bytes(2 * 17))
    vad.feed(tone(0.09))
    (end,) = vad.flush()
    assert end.t == (17000 + 1440) / RATE


def test_wav_roundtrip_and_resample(tmp_path):
    path = tmp_path / "a.wav"
    write_wav(path, tone(0.2), RATE)
    pcm, rate = read_wav(path)
    assert rate == RATE and len(pcm) == len(tone(0.2))
    assert abs(len(resample(pcm, RATE, 24000)) / 2 - 0.2 * 24000) <= 2


@pytest.fixture
def voice_home(tmp_path, monkeypatch):
    home = tmp_path / "Test 名"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(tmp_path)
    (tmp_path / "~").mkdir()
    write_wav(tmp_path / "~" / "request.wav", silence(0.01), RATE)
    return home


async def play_voice_file(argument):
    args = build_parser().parse_args(["run", "--voice-file", argument])
    return [chunk async for chunk in wav_chunks(args.voice_file, realtime=False)]


@pytest.mark.parametrize(
    ("argument", "expected"),
    [
        (os.path.join("~", "voice sample.wav"), tone),
        ("~/request.wav", tone),
        ("./~/request.wav", silence),
    ],
)
def test_voice_file_home_paths(voice_home, argument, expected):
    write_wav(voice_home / "voice sample.wav", tone(0.01), RATE)
    write_wav(voice_home / "request.wav", tone(0.01), RATE)
    assert asyncio.run(play_voice_file(argument)) == [(expected(0.01), RATE)]


def test_missing_home_recording_reports_the_argument_even_with_a_local_copy(voice_home):
    with pytest.raises(FileNotFoundError) as error:
        asyncio.run(play_voice_file("~/request.wav"))
    assert error.value.filename == "~/request.wav"


def test_voice_pipeline_acts_before_utterance_ends(tmp_path):
    path = tmp_path / "speech.wav"
    write_wav(path, silence(0.3) + tone(2.5) + silence(0.8), RATE)
    intents, finals = [], []
    pipe = VoicePipeline(
        FakeSTT("search for jev in the browser please"),
        FakeDecider({"addressed_to_agent": 0.95, "intent_complete": 0.9}),
        partial_every_s=0.3,
        on_intent=intents.append,
        on_final=finals.append,
    )
    events = asyncio.run(pipe.run(wav_chunks(path, realtime=True, chunk_ms=30)))
    intent = [e for e in events if e.kind == "intent"]
    final = [e for e in events if e.kind == "final"]
    assert intent and final
    assert intent[0].t < final[0].t  # started acting before the final transcript
    assert intents[0] != finals[0]  # the intent came from a partial
    assert finals == ["search for jev in the browser please"]


def test_voice_pipeline_ignores_background_talk(tmp_path):
    path = tmp_path / "talk.wav"
    write_wav(path, tone(0.8) + silence(0.8), RATE)
    intents = []
    pipe = VoicePipeline(
        FakeSTT("yeah see you tomorrow"), FakeDecider({"addressed_to_agent": 0.1}), on_intent=intents.append
    )
    events = asyncio.run(pipe.run(wav_chunks(path, realtime=False)))
    assert intents == [] and [e.kind for e in events][-1] == "ignored"


def test_voice_pipeline_ignores_speech_when_the_decider_fails(tmp_path):
    path = tmp_path / "talk.wav"
    write_wav(path, tone(0.8) + silence(0.8), RATE)

    class Broken(FakeDecider):
        async def decide(self, questions, **kw):
            raise RuntimeError("offline")

    intents, finals = [], []
    pipe = VoicePipeline(FakeSTT("delete the folder"), Broken(), on_intent=intents.append, on_final=finals.append)
    events = asyncio.run(pipe.run(wav_chunks(path, realtime=False)))
    assert intents == [] and finals == [] and [e.kind for e in events][-1] == "ignored"
    # No decider configured still means every utterance is for the agent.
    finals = []
    pipe = VoicePipeline(FakeSTT("open mail"), None, on_final=finals.append)
    asyncio.run(pipe.run(wav_chunks(path, realtime=False)))
    assert finals == ["open mail"]


def test_cli_parser_and_replay(tmp_path, capsys):
    args = build_parser().parse_args(["run", "--text", "x", "--provider", "fake:s"])
    assert args.live is False and args.text == "x"
    run = tmp_path / "r.jsonl"
    lines = [
        {"t": 0, "type": "session", "provider": "fake:s", "decider": "local", "live": False},
        {"t": 0.1, "type": "turn", "turn": 1, "frame_seq": 1},
        {"t": 0.5, "type": "turn_done", "turn": 1, "text": "click 1 1\n"},
        {
            "t": 0.6,
            "type": "timing",
            "turn": 1,
            "index": 1,
            "command": "click 1 1",
            "frame_t": 0.0,
            "request_t": 0.1,
            "headers_t": 0.2,
            "line_start_t": 0.3,
            "line_done_t": 0.35,
            "dispatched_t": 0.4,
            "app_response_t": None,
            "feedback_t": None,
            "extra": {},
        },
        {"t": 0.7, "type": "run_done", "status": "done", "summary": "ok"},
    ]
    run.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    assert main(["replay", str(run)]) == 0
    out = capsys.readouterr().out
    assert "click 1 1" in out and "done: ok" in out and "400" in out


def test_voice_source_failure_is_reported_not_hung(monkeypatch):
    """A mic source that fails (e.g. sounddevice missing) must end the wait
    with its error instead of hanging the run silently. No real microphone:
    the source is a stub that raises."""
    import types

    from freefall import audio, cli
    from freefall.config import Config

    async def broken_mic(*_a, **_k):
        raise RuntimeError("live mic needs the voice extra")
        yield  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(audio, "mic_chunks", broken_mic)
    cfg = Config()
    cfg.stt = "fake:hi"
    args = types.SimpleNamespace(voice_file=None)
    brain = types.SimpleNamespace()

    async def go():
        return await asyncio.wait_for(cli._voice_start(args, cfg, FakeDecider(), brain, lambda _line: None), 2)

    with pytest.raises(RuntimeError, match="live mic needs the voice extra"):
        asyncio.run(go())


@pytest.mark.parametrize(
    ("setting", "expected"),
    [
        ("", None),
        ('stt_language = ""', None),
        ('stt_language = "fr"', "fr"),
        ('stt-language = "zh"', "zh"),
    ],
)
def test_openai_transcription_language(monkeypatch, tmp_path, setting, expected):
    from email import policy
    from email.parser import BytesParser

    import httpx

    from freefall.audio import stt as stt_mod
    from freefall.config import load_config

    monkeypatch.delenv("FREEFALL_STT_LANGUAGE", raising=False)
    monkeypatch.delenv("FREEFALL_OPENAI_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    config_file = tmp_path / "config.toml"
    config_file.write_text(setting, encoding="utf-8")
    cfg = load_config(config_file)
    pcm = tone(0.1)

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.method == "POST"
        assert str(req.url) == "https://api.openai.com/v1/audio/transcriptions"
        assert req.headers["authorization"] == "Bearer test-key"
        header = f"Content-Type: {req.headers['content-type']}\r\n\r\n".encode("ascii")
        parts = BytesParser(policy=policy.default).parsebytes(header + req.content)
        fields = {part.get_param("name", header="content-disposition"): part for part in parts.iter_parts()}
        assert fields["model"].get_payload(decode=True) == b"gpt-4o-mini-transcribe"
        assert fields["response_format"].get_payload(decode=True) == b"json"
        assert fields["file"].get_filename() == "audio.wav"
        assert fields["file"].get_payload(decode=True) == stt_mod.pcm_to_wav(pcm, RATE)
        if expected is None:
            assert "language" not in fields
        else:
            assert fields["language"].get_payload(decode=True) == expected.encode("ascii")
        return httpx.Response(200, json={"text": " test transcript "})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_client:
            monkeypatch.setattr(stt_mod, "client", lambda _: mock_client)
            rec = stt_mod.make_stt(cfg.stt, cfg)
            assert await rec.transcribe(pcm, RATE) == "test transcript"

    asyncio.run(run())


def test_gemini_stt_mocked(monkeypatch):
    from unittest.mock import patch

    import httpx

    from freefall.audio import stt as stt_mod
    from freefall.config import Config

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["key"] = req.headers.get("x-goog-api-key")
        body = json.loads(req.content)
        seen["mime"] = body["contents"][0]["parts"][0]["inline_data"]["mime_type"]
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "open settings"}]}}]})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with patch.object(stt_mod, "client", return_value=mock_client):
            rec = stt_mod.make_stt("gemini:gemini-3.5-flash-lite", Config())
            text = asyncio.run(rec.transcribe(tone(0.1), RATE))
    finally:
        asyncio.run(mock_client.aclose())

    assert text == "open settings"
    assert seen["url"].endswith("/models/gemini-3.5-flash-lite:generateContent")
    assert seen["key"] == "test-key"
    assert seen["mime"] == "audio/wav"


def _stt_capture(monkeypatch, spec, env=None, config=None):
    """Transcribe through a mocked endpoint and return (text, request seen)."""
    from unittest.mock import patch

    import httpx

    from freefall.audio import stt as stt_mod
    from freefall.config import Config

    for name in ("OPENAI_API_KEY", "OPENAI_COMPATIBLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in (env or {}).items():
        monkeypatch.setenv(name, value)
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["auth"] = req.headers.get("authorization")
        seen["content"] = req.content
        return httpx.Response(200, json={"text": "open notes"})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with patch.object(stt_mod, "client", return_value=mock_client):
            rec = stt_mod.make_stt(spec, config or Config())
            text = asyncio.run(rec.transcribe(tone(0.1), RATE))
    finally:
        asyncio.run(mock_client.aclose())
    return text, seen


def test_openai_compatible_stt_works_without_a_key(monkeypatch):
    text, seen = _stt_capture(monkeypatch, "openai-compatible:local-stt")
    assert text == "open notes"
    assert seen["url"] == "http://localhost:8000/v1/audio/transcriptions"
    assert seen["auth"] is None  # no "Bearer None" sent to a keyless server


def test_openai_compatible_stt_sends_a_key_when_set(monkeypatch):
    _, seen = _stt_capture(monkeypatch, "openai-compatible:local-stt", {"OPENAI_COMPATIBLE_API_KEY": "test-key"})
    assert seen["auth"] == "Bearer test-key"


def test_hosted_openai_stt_still_needs_a_key(monkeypatch):
    import pytest

    with pytest.raises(RuntimeError, match="no API key for STT openai:gpt-4o-mini-transcribe"):
        _stt_capture(monkeypatch, "openai:gpt-4o-mini-transcribe")


def test_deepseek_stt_mocked(monkeypatch):
    from unittest.mock import patch

    import httpx
    import pytest

    from freefall.audio import stt as stt_mod
    from freefall.config import Config

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if len(seen) > 1:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json={"request_id": "r", "text": " ouvre les réglages ", "duration_ms": 100})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            with patch.object(stt_mod, "client", return_value=c):
                rec = stt_mod.make_stt("deepseek:asr", Config())
                text = await rec.transcribe(tone(0.1), RATE)
                with pytest.raises(RuntimeError, match="429: slow down"):
                    await rec.transcribe(tone(0.1), RATE)
                return text

    assert asyncio.run(run()) == "ouvre les réglages"
    assert str(seen[0].url) == "https://api.deepseek.com/v1/tools/asr"
    assert seen[0].headers["authorization"] == "Bearer test-key"
    assert b'name="file"' in seen[0].content and b"RIFF" in seen[0].content


def test_deepseek_stt_refuses_audio_over_its_cap_before_sending(monkeypatch):
    from unittest.mock import patch

    import httpx
    import pytest

    from freefall.audio import stt as stt_mod
    from freefall.config import Config

    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"text": "ok"})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            with patch.object(stt_mod, "client", return_value=c):
                rec = stt_mod.make_stt("deepseek:asr", Config())
                assert await rec.transcribe(silence(120), RATE) == "ok"  # exactly the cap is fine
                with pytest.raises(
                    stt_mod.AudioTooLong, match="at most 120 s at a time; this was 121 s, so nothing was sent"
                ):
                    await rec.transcribe(silence(120.5), RATE)

    asyncio.run(run())
    assert len(seen) == 1, "the long one never left the Mac"


def _form_field(content: bytes, name: str):
    import re

    match = re.search(rb'name="' + name.encode() + rb'"\r?\n\r?\n(.*?)\r?\n--', content, re.S)
    return match.group(1).decode("utf-8") if match else None


def test_apply_custom_words_corrects_near_matches_and_keeps_punctuation():
    from freefall.audio.stt import apply_custom_words

    assert apply_custom_words("deploy Kubernetis, then check.", ["Kubernetes"]) == "deploy Kubernetes, then check."
    assert apply_custom_words("deploy to Kubernetis", ["Kubernetes"]) == "deploy to Kubernetes"
    assert apply_custom_words("open visual studio kode", ["Visual Studio Code"]) == "open Visual Studio Code"


@pytest.mark.parametrize("custom_words", [["Velora", "Veloro"], ["Veloro", "Velora"]])
def test_apply_custom_words_fuzzy_tie_is_order_independent(custom_words):
    from freefall.audio.stt import apply_custom_words

    assert apply_custom_words("Open Velori.", custom_words) == "Open Velori."
    assert apply_custom_words("Open veloro.", custom_words) == "Open Veloro."
    assert apply_custom_words("Open Velorax.", custom_words) == "Open Velora."


def test_apply_custom_words_phrase_fuzzy_tie_does_not_rewrite_shorter_word():
    from freefall.audio.stt import apply_custom_words

    assert (
        apply_custom_words("open visual studoi", ["Visual Studio", "Visual Studox", "Visual Studoy", "Visuals"])
        == "open visual studoi"
    )


def test_apply_custom_words_keeps_combining_marks_with_their_word():
    from freefall.audio.stt import apply_custom_words

    assert apply_custom_words("रवि", ["रवि"]) == "रवि"
    assert apply_custom_words("रवाना", ["रवि"]) == "रवाना"


def test_apply_custom_words_matches_nfd_text_to_nfc_custom_word():
    import unicodedata

    from freefall.audio.stt import apply_custom_words

    nfd = unicodedata.normalize("NFD", "open café")
    assert nfd != "open café"
    assert apply_custom_words(nfd, ["Café"]) == "open Café"


def test_apply_custom_words_corrects_custom_words_embedded_in_cjk_tokens():
    from freefall.audio.stt import apply_custom_words

    assert apply_custom_words("打开freefall", ["Freefall"]) == "打开Freefall"
    assert apply_custom_words("打开 freefall", ["Freefall"]) == "打开 Freefall"
    assert apply_custom_words("在kubernetes中", ["Kubernetes"]) == "在Kubernetes中"
    assert apply_custom_words("部署，kubernetes。", ["Kubernetes"]) == "部署，Kubernetes。"
    assert apply_custom_words("豆包seed", ["豆包Seed"]) == "豆包Seed"
    assert apply_custom_words("用豆包seed", ["豆包Seed"]) == "用豆包Seed"
    assert apply_custom_words("在freefall和kubernetes中", ["Freefall", "Kubernetes"]) == "在Freefall和Kubernetes中"
    assert apply_custom_words("用豆包seed", ["Seed", "豆包Seed"]) == "用豆包Seed"
    assert apply_custom_words("打开freefall", ["Freefall", "Fall"]) == "打开Freefall"
    assert apply_custom_words("打开cafe\u0301", ["Café"]) == "打开Café"
    assert apply_custom_words("打开c++", ["C++"]) == "打开C++"
    assert apply_custom_words("打开c++语言", ["C++"]) == "打开C++语言"
    # Korean particles, Japanese iteration mark, Thai, multi-char casefold, and untouched NFD prefix.
    assert apply_custom_words("freefall을 열어줘", ["Freefall"]) == "Freefall을 열어줘"
    assert apply_custom_words("kubernetes에서", ["Kubernetes"]) == "Kubernetes에서"
    assert apply_custom_words("時々freefall", ["Freefall"]) == "時々Freefall"
    assert apply_custom_words("เปิดfreefall", ["Freefall"]) == "เปิดFreefall"
    assert apply_custom_words("打开straße", ["Strasse"]) == "打开Strasse"
    assert apply_custom_words("打开i\u0307stanbul", ["İstanbul"]) == "打开İstanbul"
    assert apply_custom_words("か\u3099freefall", ["Freefall"]) == "か\u3099Freefall"


def test_apply_custom_words_never_fuzzy_matches_or_splits_unspaced_script_tokens():
    import unicodedata

    from freefall.audio.stt import _is_unspaced_script, _near_match, apply_custom_words

    assert _is_unspaced_script("打") and _is_unspaced_script("あ") and _is_unspaced_script("カ")
    assert _is_unspaced_script("을") and _is_unspaced_script("々") and _is_unspaced_script("ｶ")
    assert _is_unspaced_script("ㄅ") and _is_unspaced_script("ก") and _is_unspaced_script("ກ")
    assert _is_unspaced_script("ក") and _is_unspaced_script("က")
    assert not _is_unspaced_script("a") and not _is_unspaced_script("र")
    assert not _near_match("打开freefall", "Freefall")
    assert not _near_match("kubernetes에서", "Kubernetes")
    assert apply_custom_words("打开kubernetis", ["Kubernetes"]) == "打开kubernetis"
    assert apply_custom_words("用豆包sead", ["豆包Seed"]) == "用豆包sead"
    assert apply_custom_words("kubernetis에서", ["Kubernetes"]) == "kubernetis에서"
    assert apply_custom_words("打开freefalls", ["Freefall"]) == "打开freefalls"
    assert apply_custom_words("用myfreefall", ["Freefall"]) == "用myfreefall"
    assert apply_custom_words("用豆包seeds", ["豆包Seed"]) == "用豆包seeds"
    assert apply_custom_words("打开freefall", ["Fall"]) == "打开freefall"
    assert apply_custom_words("打开maß", ["Ass"]) == "打开maß"
    assert apply_custom_words("用gpt4写", ["GPT"]) == "用gpt4写"
    # Unchanged matches must keep NFD bytes intact.
    assert apply_custom_words("豆包か\u3099", ["豆包"]) == "豆包か\u3099"
    nfd = unicodedata.normalize("NFD", "打开 café")
    assert apply_custom_words(nfd, ["Freefall"]) == nfd


def test_iter_words_keeps_c_plus_plus_c_sharp_and_apostrophes():
    from freefall.audio.stt import _iter_words, apply_custom_words

    assert [w for _, _, w in _iter_words("C++ C# don't don\u2019t Freefall")] == [
        "C++",
        "C#",
        "don't",
        "don\u2019t",
        "Freefall",
    ]
    assert apply_custom_words("i use c++ and c#", ["C++", "C#"]) == "i use C++ and C#"
    assert apply_custom_words("they say don't loudly", ["Don't"]) == "they say Don't loudly"


def test_apply_custom_words_exact_case_insensitive_matches_adopt_spelling():
    from freefall.audio.stt import apply_custom_words

    assert apply_custom_words("tell tess and anna", ["Tess", "Anna"]) == "tell Tess and Anna"
    assert (
        apply_custom_words("ask jev about kubernetes and groq", ["Jev", "Kubernetes", "Groq"])
        == "ask Jev about Kubernetes and Groq"
    )
    assert apply_custom_words("open freefall", ["Freefall"]) == "open Freefall"
    # Exact matches still work even when the word is a common English word.
    assert apply_custom_words("open the windows", ["Windows"]) == "open the Windows"


def test_apply_custom_words_never_rewrites_common_words_for_short_names():
    from freefall.audio.stt import apply_custom_words

    assert apply_custom_words("yes, delete it", ["Tess"]) == "yes, delete it"
    assert apply_custom_words("open Safari and Mail", ["Anna"]) == "open Safari and Mail"
    assert apply_custom_words("make a new note", ["Mike"]) == "make a new note"
    assert apply_custom_words("save the file", ["Dave"]) == "save the file"
    assert apply_custom_words("running late", ["Kate"]) == "running late"
    assert apply_custom_words("grow the window", ["Groq"]) == "grow the window"
    assert apply_custom_words("next tab", ["Nest"]) == "next tab"


def test_apply_custom_words_leaves_unrelated_words_untouched():
    from freefall.audio.stt import apply_custom_words

    assert apply_custom_words("the cat sat on the mat", ["car"]) == "the cat sat on the mat"
    assert apply_custom_words("the cat sat on the mat", ["Jev"]) == "the cat sat on the mat"
    assert apply_custom_words("open Safari now", ["OpenAI"]) == "open Safari now"
    assert apply_custom_words("nothing here", []) == "nothing here"
    # Common English words are never fuzzy-replaced, even by a 6+ letter word.
    assert apply_custom_words("open the window", ["Windows"]) == "open the window"


def test_near_match_checks_length_before_folding_repeats():
    from freefall.audio.stt import _near_match

    # Folding would make these alike, but the raw lengths are under 6 letters.
    assert not _near_match("Tesss", "Tess")
    assert not _near_match("Annaaa", "Anna")
    assert not _near_match("Jeeeev", "Jev")
    # Raw lengths pass 6, but folding collapses below the post-fold guard.
    assert not _near_match("aaaaaa", "aaaaab")
    # Doubled letters still count once for genuinely long words.
    assert _near_match("Kubernetes", "Kuberneetes")


def test_apply_custom_words_normalizes_and_caps_entries():
    from freefall.audio.stt import apply_custom_words

    assert apply_custom_words("open jeff", ["  ", "", "\t"]) == "open jeff"
    assert apply_custom_words("open jeff", [" Jev "]) == "open jeff"  # short words only match exactly
    assert apply_custom_words("open jev", [" Jev "]) == "open Jev"
    assert apply_custom_words("jev and JEV", ["Jev", "jev"]) == "Jev and Jev"
    first_hundred = [f"Term{i:03d}" for i in range(100)]
    assert apply_custom_words("term000 and term099", first_hundred) == "Term000 and Term099"
    assert apply_custom_words("zanzibarian", first_hundred + ["Zanzibarian"]) == "zanzibarian"


def test_config_custom_words_normalization_env_and_toml(tmp_path, monkeypatch):
    import pytest

    from freefall.config import MAX_STT_CUSTOM_WORDS, Config, load_config

    path = tmp_path / "custom.toml"
    path.write_text('stt_custom_words = [" Jev ", "jev", "", "Kubernetes"]\n', encoding="utf-8")
    assert load_config(path).stt_custom_words == ["Jev", "Kubernetes"]

    empty = tmp_path / "empty.toml"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_STT_CUSTOM_WORDS", "Jev\nKubernetes, jev , ")
    assert load_config(empty).stt_custom_words == ["Jev", "Kubernetes"]
    monkeypatch.delenv("FREEFALL_STT_CUSTOM_WORDS")
    words = [f"Word{i}" for i in range(150)]
    assert len(load_config(empty, {"stt_custom_words": words}).stt_custom_words) == MAX_STT_CUSTOM_WORDS

    with pytest.raises(ValueError, match="stt_custom_words"):
        Config(stt_custom_words="not a list")
    with pytest.raises(ValueError, match="stt_custom_words"):
        load_config(path, {"stt_custom_words": "not a list"})
    bad = tmp_path / "bad.toml"
    bad.write_text('stt_custom_words = "Jev"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="stt_custom_words"):
        load_config(bad)


def test_a_cloned_repo_config_cannot_set_custom_words(tmp_path, monkeypatch, capsys):
    import freefall.config as config

    repo = tmp_path / "repo"
    repo.mkdir()
    user = tmp_path / "user.toml"
    user.write_text('stt_custom_words = ["UserWord"]\n', encoding="utf-8")
    monkeypatch.setattr(config, "CONFIG_PATHS", [user, config.CWD_CONFIG])
    monkeypatch.chdir(repo)
    monkeypatch.delenv("FREEFALL_STT_CUSTOM_WORDS", raising=False)
    (repo / "freefall.toml").write_text('stt_custom_words = ["RepoWord"]\nmax_turns = 7\n', encoding="utf-8")
    cfg = config.load_config()
    assert cfg.stt_custom_words == ["UserWord"] and cfg.max_turns == 7
    assert "stt_custom_words" in capsys.readouterr().err
    # The user's own config (or --config) and the real environment still set it.
    assert config.load_config(user).stt_custom_words == ["UserWord"]
    assert config.load_config(repo / "freefall.toml").stt_custom_words == ["RepoWord"]
    monkeypatch.setenv("FREEFALL_STT_CUSTOM_WORDS", "EnvWord")
    assert config.load_config().stt_custom_words == ["EnvWord"]


def test_only_stt_custom_words_env_splits_newlines(tmp_path, monkeypatch):
    from freefall.config import load_config

    empty = tmp_path / "empty.toml"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("FREEFALL_STT_CUSTOM_WORDS", "Jev\nKubernetes, jev , ")
    monkeypatch.setenv("FREEFALL_EXCLUDE_BUNDLE_IDS", "com.a.app\ncom.b.app,com.c.app")
    cfg = load_config(empty)
    assert cfg.stt_custom_words == ["Jev", "Kubernetes"]
    # Other list env vars keep the standard comma-only meaning (no newline
    # splitting and no trimming).
    assert cfg.exclude_bundle_ids == ["com.a.app\ncom.b.app", "com.c.app"]


def test_openai_compatible_stt_sends_custom_words_prompt(monkeypatch):
    from freefall.config import Config

    cfg = Config(stt_custom_words=["Jev", "Kubernetes"])
    text, seen = _stt_capture(monkeypatch, "openai-compatible:local-stt", config=cfg)
    assert text == "open notes"
    assert _form_field(seen["content"], "prompt") == "Jev, Kubernetes"


def test_openai_stt_sends_custom_words_prompt(monkeypatch):
    from freefall.config import Config

    cfg = Config(stt_custom_words=["Jev"])
    _, seen = _stt_capture(monkeypatch, "openai:gpt-4o-mini-transcribe", {"OPENAI_API_KEY": "test-key"}, config=cfg)
    assert _form_field(seen["content"], "prompt") == "Jev"


def test_openai_compatible_stt_omits_empty_prompt(monkeypatch):
    from freefall.config import Config

    _, seen = _stt_capture(monkeypatch, "openai-compatible:local-stt", config=Config())
    assert _form_field(seen["content"], "prompt") is None
    _, seen = _stt_capture(monkeypatch, "openai-compatible:local-stt", config=Config(stt_custom_words=["  ", ""]))
    assert _form_field(seen["content"], "prompt") is None


def test_gemini_stt_prompt_and_post_correction_include_custom_words(monkeypatch):
    from unittest.mock import patch

    import httpx

    from freefall.audio import stt as stt_mod
    from freefall.config import Config

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        seen["prompt"] = body["contents"][0]["parts"][1]["text"]
        return httpx.Response(
            200, json={"candidates": [{"content": {"parts": [{"text": "I opened jev on Kubernetis"}]}}]}
        )

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with patch.object(stt_mod, "client", return_value=mock_client):
            rec = stt_mod.make_stt("gemini:gemini-3.5-flash-lite", Config(stt_custom_words=["Jev", "Kubernetes"]))
            text = asyncio.run(rec.transcribe(tone(0.1), RATE))
    finally:
        asyncio.run(mock_client.aclose())

    assert text == "I opened Jev on Kubernetes"
    assert "Jev" in seen["prompt"] and "Kubernetes" in seen["prompt"]
    assert seen["prompt"].startswith(stt_mod.GeminiTranscription._PROMPT)


def test_voice_pipeline_post_corrects_fake_stt_transcripts(tmp_path):
    from freefall.audio import make_stt
    from freefall.config import Config

    path = tmp_path / "speech.wav"
    write_wav(path, silence(0.3) + tone(2.0) + silence(0.8), RATE)
    cfg = Config(stt="fake:open jev in kubernetis", stt_custom_words=["Jev", "Kubernetes"])
    finals = []
    pipe = VoicePipeline(make_stt(cfg.stt, cfg), None, on_final=finals.append)
    asyncio.run(pipe.run(wav_chunks(path, realtime=False)))
    assert finals == ["open Jev in Kubernetes"]
