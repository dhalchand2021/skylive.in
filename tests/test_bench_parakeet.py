"""Exercise the Parakeet benchmark offline with a framed subprocess and synthetic PCM."""

from __future__ import annotations

import asyncio
import hashlib
import platform
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
PYTHON = [sys.executable, "-I", "-S", "-u", "-c"]
REPLY = '{"text":"ok","cpuNS":1,"peakRSS":2}'
ECHO = """
import hashlib, json, os, sys
assert "FREEFALL_TEST_SECRET" not in os.environ
stream = sys.stdin.buffer
requests = 0
while header := stream.read(4):
    size = int.from_bytes(header, "little")
    assert 4800 <= size <= 720000
    pcm = stream.read(size)
    assert len(pcm) == size
    requests += 1
    label = "primed " if "--prime" in sys.argv else ""
    print(json.dumps(dict(text=label + hashlib.sha256(pcm).hexdigest(), cpuNS=requests * 1000000, peakRSS=1048576)))
"""


@pytest.fixture(scope="module")
def bench():
    sys.path.insert(0, str(SCRIPTS))
    try:
        import bench_parakeet

        yield bench_parakeet
    finally:
        sys.path.remove(str(SCRIPTS))
        sys.modules.pop("bench_parakeet", None)
        sys.modules.pop("bench_speed", None)


def test_all_modes_send_the_same_pcm_and_only_reuse_keeps_a_warm_worker(bench, tmp_path, monkeypatch):
    from freefall.audio import local_speech

    def transcribe(pcm, rate):
        assert rate == 24000
        return hashlib.sha256(pcm).hexdigest()

    # Two 100 ms clips with a known 20 ms silent tail.
    clips = {"scroll": b"\0\x20" * 1920 + bytes(960), "find": b"\0\x40" * 1920 + bytes(960)}
    for name in clips:
        (tmp_path / f"{name}.wav").touch()
    monkeypatch.setattr(bench, "FIX", tmp_path)
    monkeypatch.setattr(bench, "load_pcm", clips.__getitem__)
    monkeypatch.setattr(local_speech, "Model", lambda spec: SimpleNamespace(transcribe=transcribe))
    # Windows has no resource module.
    usage = SimpleNamespace(ru_maxrss=1, ru_utime=0.0, ru_stime=0.0)
    resource = SimpleNamespace(RUSAGE_SELF=0, RUSAGE_CHILDREN=-1, getrusage=lambda _: usage)
    monkeypatch.setitem(sys.modules, "resource", resource)
    monkeypatch.setenv("FREEFALL_TEST_SECRET", "must stay in the parent")
    report = asyncio.run(bench.benchmark([*PYTHON, ECHO], runs=2, compare=True))
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in clips.items()}
    assert report["pcm_sha256"] == hashes
    for run in (1, 2):
        rows = [r for r in report["rows"] if r["run"] == run]
        modes = ["onnx", "release", "first-packet", "primed", "reuse"]
        assert [r["mode"] for r in rows] == [m for m in (modes if run == 1 else reversed(modes)) for _ in clips]
        for mode in modes:
            batch = [r for r in rows if r["mode"] == mode]
            assert {r["clip"] for r in batch} == set(clips)
            # The reused process first handled a warmup, then both measured clips.
            if mode != "onnx":
                assert [r["cpuNS"] for r in batch] == ([2000000, 3000000] if mode == "reuse" else [1000000] * 2)
            for row in batch:
                assert row["text"] == ("primed " if mode == "primed" else "") + hashes[row["clip"]]
                assert row["speech_ms"] - row["wait_ms"] == pytest.approx(20)
    lines = bench.summary(report).splitlines()
    assert next(line for line in lines if line.startswith("primed")).split()[-1] == "4"


@pytest.mark.parametrize("blank", ["", " \t\n"])
def test_blank_onnx_warmup_cannot_count_as_first_text(bench, monkeypatch, blank):
    from freefall.audio import local_speech

    replies = iter([blank])
    model = SimpleNamespace(transcribe=lambda pcm, rate: next(replies, "Scroll down."))
    monkeypatch.setattr(local_speech, "Model", lambda spec: model)
    monkeypatch.setattr(bench, "helper", lambda _: pytest.fail("Core ML started after a blank ONNX warm-up"))
    with pytest.raises(RuntimeError, match="No ONNX transcript"):
        asyncio.run(bench.benchmark([], runs=1, compare=True))


def test_bad_frames_never_reach_the_worker_and_both_limits_are_inclusive(bench):
    async def check():
        async with bench.helper([*PYTHON, ECHO]) as proc:
            for n in (0, 4798, 4801, 720002):
                with pytest.raises(ValueError, match="PCM16"):
                    await bench.request(proc, bytes(n))
            for n in (4800, 720000):
                assert (await bench.request(proc, bytes(n)))["text"] == hashlib.sha256(bytes(n)).hexdigest()

    asyncio.run(check())


@pytest.mark.parametrize(
    "reply",
    [
        "",
        f"print({REPLY!r}, end='')",  # valid JSON but no newline before EOF
        "print('{}')",
        'print(\'{"text": "ok"}\')',  # missing counters
        'print(\'{"text":"ok","cpuNS":true,"peakRSS":1}\')',
        'print(\'{"text":"ok","cpuNS":1,"peakRSS":1,"peakNeural":"unknown"}\')',
        f"print({REPLY!r})\nsys.exit(70)",
    ],
)
def test_an_incomplete_reply_or_a_failed_exit_cannot_count_as_a_fast_result(bench, reply):
    async def check():
        async with bench.helper([*PYTHON, "import sys\nsys.stdin.buffer.read(4804)\n" + reply]) as proc:
            await bench.request(proc, bytes(4800))

    with pytest.raises(RuntimeError):
        asyncio.run(check())


def test_timeout_reaps_the_child(bench, monkeypatch):
    monkeypatch.setattr(bench, "TIMEOUT", 0)

    async def check():
        with pytest.raises(TimeoutError):
            async with bench.helper([*PYTHON, "import sys\nsys.stdin.buffer.read()"]) as proc:
                await bench.request(proc, bytes(4800))
        assert proc.returncode is not None

    asyncio.run(check())


def test_verify_rejects_a_same_size_cache_change_without_replacing_it(bench, tmp_path, monkeypatch):
    monkeypatch.setattr(bench, "MANIFEST", tmp_path / "weights.sha256")
    model = tmp_path / "weight.bin"
    model.write_bytes(b"abcdef")
    digest = hashlib.sha256(model.read_bytes()).hexdigest()
    bench.MANIFEST.write_text(f"{digest}  {model.name}\n")
    bench.verify(tmp_path, compare=False)
    model.write_bytes(b"abcdeg")
    with pytest.raises(ValueError, match="weight.bin"):
        bench.verify(tmp_path, compare=False)
    assert model.read_bytes() == b"abcdeg"


def test_summary_uses_interpolated_percentiles_and_separate_memory_peaks(bench):
    rows = [{"ms": 20.0, "peakRSS": 2**20}, {"ms": 10.0, "peakRSS": 2**21}]
    assert bench.wait_times(rows, "ms") == "15.0/19.5"
    assert bench.peak_mib(rows, "peakRSS") == "2.0"
    assert bench.peak_mib(rows, "peakNeural") == "-"


@pytest.mark.skipif(sys.platform != "darwin" or platform.machine() != "arm64", reason="Apple silicon only")
def test_swift_helper_without_models_fails_without_a_transcript(bench, tmp_path):
    binary = tmp_path / "bench"
    bench.build(binary)
    result = subprocess.run([binary, tmp_path], input=b"", capture_output=True, timeout=30)
    assert result.returncode == 70
    assert result.stdout == b""
