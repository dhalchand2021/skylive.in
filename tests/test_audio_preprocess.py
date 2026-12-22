"""Offline unit tests for speech signal conditioning (`freefall.audio.preprocess`)."""

from __future__ import annotations

import array
import math

import pytest

from freefall.audio import preprocess


def _sine_pcm16(freq_hz: float, duration_s: float, rate: int, amp: float = 0.25, dc: float = 0.0) -> bytes:
    n = int(rate * duration_s)
    vals = array.array(
        "h",
        (
            max(-32768, min(32767, int(round((dc + amp * math.sin(2.0 * math.pi * freq_hz * i / rate)) * 32767.0))))
            for i in range(n)
        ),
    )
    return vals.tobytes()


def _rms_linear(pcm: bytes) -> float:
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) // 2 * 2])
    if not s:
        return 0.0
    return math.sqrt(sum((v / 32768.0) ** 2 for v in s) / len(s))


def test_hpf_strips_dc_offset_and_low_frequency_rumble_while_preserving_speech():
    rate = 24000
    # Heavy DC bias (0.20) + 35 Hz chassis rumble (0.12) should be attenuated heavily.
    rumble = _sine_pcm16(35.0, 0.5, rate, amp=0.12, dc=0.20)
    out_rumble, report_rumble = preprocess.preprocess_for_asr(rumble, rate, 16000)
    assert out_rumble
    assert report_rumble.hp_rms_db < report_rumble.raw_rms_db - 10.0

    # 800 Hz speech-band tone passes cleanly with near-unity gain.
    speech = _sine_pcm16(800.0, 0.5, rate, amp=0.15)
    out_speech, report_speech = preprocess.preprocess_for_asr(speech, rate, 16000)
    assert out_speech
    assert abs(report_speech.hp_rms_db - report_speech.raw_rms_db) < 1.0


def test_polyphase_24k_to_16k_rejects_above_nyquist_aliasing():
    # A 10 kHz tone at 24 kHz is above the 8 kHz Nyquist of 16 kHz:
    # unfiltered decimation aliases it into 6 kHz at full amplitude, whereas our
    # 24-tap Blackman-windowed polyphase FIR must attenuate it by > 40 dB.
    hi_freq = _sine_pcm16(10_000.0, 0.4, 24000, amp=0.5)
    s_in = [v / 32768.0 for v in array.array("h", hi_freq)]
    resampled_py = preprocess.resample_antialiased(s_in, 24000, 16000)
    rms_out = math.sqrt(sum(v * v for v in resampled_py[32:-32]) / max(1, len(resampled_py) - 64))
    atten_db = 20.0 * math.log10(max(1e-7, rms_out) / (0.5 / math.sqrt(2)))
    assert atten_db < -40.0, f"expected > 40 dB stopband rejection at 10 kHz, got {atten_db:.1f} dB"

    # Meanwhile a 1 kHz speech tone passes through with < 0.5 dB ripple.
    lo_freq = _sine_pcm16(1_000.0, 0.4, 24000, amp=0.4)
    s_lo = [v / 32768.0 for v in array.array("h", lo_freq)]
    res_lo = preprocess.resample_antialiased(s_lo, 24000, 16000)
    rms_lo = math.sqrt(sum(v * v for v in res_lo[32:-32]) / max(1, len(res_lo) - 64))
    pass_db = 20.0 * math.log10(rms_lo / (0.4 / math.sqrt(2)))
    assert abs(pass_db) < 0.5, f"expected flat 1 kHz passband, got {pass_db:.2f} dB"


def test_agc_boosts_quiet_speech_without_clipping_or_amplifying_fan_noise():
    rate = 24000
    # Quiet speaker (-34 dBFS speech) in a quiet room -> boosted cleanly toward -20 dBFS.
    quiet_room = _sine_pcm16(200.0, 0.4, rate, amp=0.0005)
    quiet_speech = _sine_pcm16(500.0, 0.6, rate, amp=0.028)
    out, rep = preprocess.preprocess_for_asr(quiet_room + quiet_speech + quiet_room, rate, 16000)
    assert out
    assert rep.gain_db > 6.0 and rep.out_rms_db > rep.raw_rms_db + 4.0
    assert rep.out_peak_db <= -0.05

    # Loud hot speech (-5 dBFS) -> gently attenuated and soft-limited with ZERO hard clipping.
    hot = _sine_pcm16(500.0, 0.6, rate, amp=0.85)
    out_hot, rep_hot = preprocess.preprocess_for_asr(hot, rate, 16000)
    assert out_hot and rep_hot.gain_db < 0.0 and rep_hot.out_peak_db <= -0.05

    # Noisy fan (-43 dBFS) + quiet speech (-35 dBFS): noise-floor cap (-38 dBFS) limits gain to <= ~5 dB.
    fan = _sine_pcm16(220.0, 0.5, rate, amp=0.01)
    out_noisy, rep_noisy = preprocess.preprocess_for_asr(fan + quiet_speech + fan, rate, 16000)
    assert out_noisy and rep_noisy.gain_db <= 6.5


def test_trims_long_dead_silence_with_preroll_and_edge_padding_and_pure_python_parity(monkeypatch):
    rate = 24000
    lead = b"\x00\x00" * (rate * 2)  # 2.0 s dead air
    speech = _sine_pcm16(440.0, 0.6, rate, amp=0.18)
    trail = b"\x00\x00" * (rate * 2)  # 2.0 s dead air
    raw = lead + speech + trail

    out_np, rep_np = preprocess.preprocess_for_asr(raw, rate, 16000)
    assert rep_np.trimmed_lead_ms >= 1500
    assert rep_np.trimmed_trail_ms >= 1500
    # Preserves 0.6 s speech + 180 ms pre-roll + 220 ms post-roll ~= 1.0 s.
    assert 0.85 <= rep_np.out_s <= 1.20
    diag = rep_np.format_diag()
    assert "raw=4.60s->" in diag and "gain=" in diag and "trim=" in diag

    # Pure-Python fallback (without numpy) produces nearly identical output and stats.
    monkeypatch.setattr(preprocess, "_np", None)
    out_py, rep_py = preprocess.preprocess_for_asr(raw, rate, 16000)
    assert abs(rep_py.out_s - rep_np.out_s) < 0.03
    assert abs(_rms_linear(out_py) - _rms_linear(out_np)) < 0.015

    # Short utterance touching start/end gets clean edge cushion padding without dropping content.
    short_speech = _sine_pcm16(440.0, 0.35, rate, amp=0.18)
    out_short, rep_short = preprocess.preprocess_for_asr(short_speech, rate, 16000)
    assert out_short and rep_short.out_s > 0.45

    # Empty / degenerate inputs never crash.
    out_empty, rep_empty = preprocess.preprocess_for_asr(b"", 24000, 16000)
    assert out_empty == b"" and rep_empty.raw_s == 0.0
    out_odd, _ = preprocess.preprocess_for_asr(b"\x01", 24000, 16000)
    assert out_odd == b""


@pytest.mark.parametrize("src_rate", [8000, 16000, 24000, 44100, 48000])
def test_preprocess_supports_common_sample_rates(src_rate):
    pcm = _sine_pcm16(600.0, 0.4, src_rate, amp=0.16)
    out, rep = preprocess.preprocess_for_asr(pcm, src_rate, 16000)
    assert out and rep.out_s >= 0.35


def test_sparse_faint_click_noise_is_not_boosted_by_agc():
    """A brief -42 dBFS bump inside 1.2 s of silence (< 20% voiced) must not get +15 dB AGC."""
    rate = 24000
    silence = b"\x00\x00" * (rate // 2)  # 0.5 s silence on each side
    faint_bump = _sine_pcm16(350.0, 0.14, rate, amp=0.011)  # ~-42 dBFS, ~12% voiced
    out_noise, rep_noise = preprocess.preprocess_for_asr(silence + faint_bump + silence, rate, 16000)
    assert out_noise
    assert rep_noise.voiced_ratio < 0.20
    assert rep_noise.speech_rms_db < -38.0
    assert rep_noise.gain_db == 0.0

    # Sustained quiet speech (-41 dBFS, >= 20% voiced) with normal lead/trail quiet still receives AGC gain.
    pad = b"\x00\x00" * (rate // 4)
    quiet_talk = _sine_pcm16(440.0, 0.8, rate, amp=0.0125)
    out_talk, rep_talk = preprocess.preprocess_for_asr(pad + quiet_talk + pad, rate, 16000)
    assert out_talk
    assert rep_talk.voiced_ratio >= 0.20
    assert rep_talk.gain_db > 5.0
