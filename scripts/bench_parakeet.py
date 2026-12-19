"""Compare native Core ML with Freefall's Parakeet on the same local WAVs.

    make bench-parakeet ARGS="--runs 4 --output .scratch/parakeet.json"

No mic, network, planner or actions. See docs/bench-parakeet.md for setup and clocks.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path

from bench_speed import CHUNK_S, FIX, RATE, last_voiced_s, load_pcm, pct

SPEC = "parakeet:v3"
REVISION = "7dd20fe6b1797d35f5e3307e8b1732d9a178edfe"
DEFAULT_DIR = Path.home() / "Library/Application Support/FluidAudio/Models/parakeet-tdt-0.6b-v3"
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "app/Sources/freefall-parakeet/main.swift"
MANIFEST = ROOT / "src/freefall/audio/parakeet_coreml.sha256"
MODES = ("release", "first-packet", "primed", "reuse")
TIMEOUT = 120  # First use can include several seconds of Core ML specialization.


def check_file(path: Path, expected: str) -> None:
    if path.is_file():
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == expected:
                return
    raise ValueError(f"Missing or mismatched model file {path.name}. See docs/bench-parakeet.md.")


def verify(folder: Path, compare: bool) -> None:
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        digest, name = line.split()
        check_file(folder / name, digest)
    if compare:
        from freefall.audio import local_speech

        if problem := local_speech.problem(SPEC):
            raise ValueError(f"{problem} Use --coreml-only to skip ONNX.")
        for name, (_, _, digest) in local_speech.MODELS[SPEC].files.items():
            check_file(local_speech.model_dir(SPEC) / name, digest)


def build(binary: Path) -> None:
    subprocess.run(
        [
            "xcrun",
            "swiftc",
            "-target",
            "arm64-apple-macos14.0",
            "-swift-version",
            "6",
            "-O",
            "-warnings-as-errors",
            str(SOURCE),
            "-o",
            str(binary),
        ],
        check=True,
    )


@asynccontextmanager
async def helper(command: list[str]):
    # The worker needs only its model directory. Do not pass provider credentials.
    env = {k: os.environ[k] for k in ("TMPDIR", "LANG", "SystemRoot") if k in os.environ}
    proc = await asyncio.create_subprocess_exec(
        *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, env=env
    )
    try:
        yield proc
        proc.stdin.close()
        async with asyncio.timeout(10):
            if await proc.stdout.read(1) or await proc.wait():
                raise RuntimeError("Unexpected helper output or exit status")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.communicate()


async def request(proc: asyncio.subprocess.Process, pcm: bytes) -> dict:
    """One UInt32LE byte count and mono PCM16LE, then a single bounded JSON line."""
    samples, odd = divmod(len(pcm), 2)
    if odd or not RATE // 10 <= samples <= 15 * RATE:
        raise ValueError("Expected 0.1 to 15 seconds of PCM16 at 24 kHz")
    async with asyncio.timeout(TIMEOUT):
        proc.stdin.write(len(pcm).to_bytes(4, "little") + pcm)
        await proc.stdin.drain()
        line = await proc.stdout.readline()
    if not line.endswith(b"\n"):
        raise RuntimeError("Incomplete Core ML reply")
    result = json.loads(line)
    if not isinstance(result, dict) or not isinstance(result.get("text"), str) or not result["text"].strip():
        raise RuntimeError("No transcript for a voiced fixture")
    for key in ("cpuNS", "peakRSS", "peakNeural"):
        if key == "peakNeural" and key not in result:
            continue
        if type(result.get(key)) is not int or result[key] < 0:
            raise RuntimeError("Invalid helper counters")
    return result


def child_cpu() -> float:
    import resource

    times = resource.getrusage(resource.RUSAGE_CHILDREN)
    return times.ru_utime + times.ru_stime


def onnx_transcript(onnx, pcm: bytes) -> tuple[str, float]:
    """Use the same completion time and success criterion for warmup and measured clips."""
    text = onnx.transcribe(pcm, RATE)
    done = time.perf_counter()
    if not text.strip():
        raise RuntimeError("No ONNX transcript for a voiced fixture")
    return text, done


async def measure(mode: str, pcm: bytes, command: list[str], worker, onnx) -> dict:
    """All paths get the complete clip at release. Only process preparation can overlap playback."""
    extra = 0.0
    cpu = time.process_time()
    release = time.perf_counter()
    if mode == "onnx":
        import resource

        text, done = onnx_transcript(onnx, pcm)
        result = {"text": text, "peakRSS": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
    elif mode == "reuse":
        result = await request(worker, pcm)
        done = time.perf_counter()
    else:
        before = child_cpu()
        if mode in ("first-packet", "primed"):
            release += len(pcm) / (2 * RATE) - CHUNK_S
        async with helper(command + (["--prime"] if mode == "primed" else [])) as fresh:
            if mode != "release":
                await asyncio.sleep(max(0, release - time.perf_counter()))
            result = await request(fresh, pcm)
        done = time.perf_counter()  # includes EOF and exit for a fresh helper
        extra = child_cpu() - before
    cpu_ms = (time.process_time() - cpu + extra) * 1000
    wait_ms = (done - release) * 1000
    tail_ms = (len(pcm) / (2 * RATE) - last_voiced_s(pcm)) * 1000
    return dict(**result, wait_ms=wait_ms, speech_ms=wait_ms + tail_ms, cpu_ms=cpu_ms)


async def benchmark(command: list[str], runs: int, compare: bool) -> dict:
    clips = {p.stem: load_pcm(p.stem) for p in sorted(FIX.glob("*.wav"))}
    modes = (("onnx",) if compare else ()) + MODES
    rows = []
    first = {}
    onnx = None
    warmup = clips["scroll"]
    if compare:
        from freefall.audio import local_speech

        start = time.perf_counter()
        onnx = local_speech.Model(SPEC)
        _, done = onnx_transcript(onnx, warmup)
        first["onnx"] = (done - start) * 1000
    start = time.perf_counter()
    async with helper(command) as initial:
        await request(initial, warmup)
        first["coreml"] = (time.perf_counter() - start) * 1000

    for rep in range(runs):
        order = list(clips)
        random.Random(1526 + rep).shuffle(order)
        for mode in modes if rep % 2 == 0 else reversed(modes):
            # Avoid charging a shared encoder to a second, idle Core ML process.
            context = helper(command) if mode == "reuse" else nullcontext()
            async with context as worker:
                if worker:
                    previous = (await request(worker, warmup))["cpuNS"]
                for name in order:
                    pcm = clips[name]
                    row = await measure(mode, pcm, command, worker, onnx)
                    if worker:
                        row["cpu_ms"] += (row["cpuNS"] - previous) / 1e6
                        previous = row["cpuNS"]
                    rows.append(dict(mode=mode, clip=name, run=rep + 1, **row))
    return {
        "coreml_revision": REVISION,
        "first_to_text_ms": first,
        "pcm_sha256": {key: hashlib.sha256(pcm).hexdigest() for key, pcm in clips.items()},
        "rows": rows,
    }


def wait_times(batch: list[dict], key: str) -> str:
    values = [r[key] for r in batch]
    return f"{pct(values, 0.5):.1f}/{pct(values, 0.95):.1f}"


def peak_mib(batch: list[dict], key: str) -> str:
    if any(key not in r for r in batch):
        return "-"
    return f"{max(r[key] for r in batch) / 2**20:.1f}"


def summary(report: dict) -> str:
    rows = report["rows"]
    reference = "onnx" if "onnx" in report["first_to_text_ms"] else "reuse"
    expected = {(r["run"], r["clip"]): r["text"] for r in rows if r["mode"] == reference}
    header = "mode             n    release ms    speech ms   CPU ms   RSS MiB  neural MiB   different"
    lines = [
        "First load through text (ms)  " + "  ".join(f"{k} {v:.1f}" for k, v in report["first_to_text_ms"].items()),
        "Wait times are p50/p95. Text compared with " + reference + ".",
        header,
    ]
    for mode in dict.fromkeys(r["mode"] for r in rows):
        batch = [r for r in rows if r["mode"] == mode]

        cpu = statistics.mean(r["cpu_ms"] for r in batch)
        count = sum(r["text"] != expected[r["run"], r["clip"]] for r in batch)
        lines.append(
            f"{mode:<14}{len(batch):4} {wait_times(batch, 'wait_ms'):>13} {wait_times(batch, 'speech_ms'):>12} {cpu:8.1f}"
            f" {peak_mib(batch, 'peakRSS'):>9} {peak_mib(batch, 'peakNeural'):>11} {count:11}"
        )
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--coreml-dir", type=Path, default=DEFAULT_DIR, help="Verified FluidAudio folder")
    p.add_argument("--coreml-only", action="store_true", help="Skip Freefall's installed ONNX model")
    p.add_argument("--runs", type=int, default=4, help="Repetitions per fixture and mode (default 4)")
    p.add_argument("--output", type=Path, help="Write synthetic fixture transcripts and raw measurements to JSON")
    args = p.parse_args()
    if sys.platform != "darwin" or platform.machine() != "arm64" or int(platform.mac_ver()[0].split(".")[0]) < 14:
        p.error("Requires macOS 14 or later on Apple silicon with a native arm64 Python")
    if not 1 <= args.runs <= 100:
        p.error("--runs must be between 1 and 100")
    folder = args.coreml_dir.expanduser().resolve()
    compare = not args.coreml_only
    os.environ["HF_HUB_OFFLINE"] = "1"
    try:
        verify(folder, compare)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
        chip = subprocess.check_output(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "parakeet"
            build(binary)
            report = asyncio.run(benchmark([str(binary), str(folder)], args.runs, compare))
        report.update(chip=chip, macos=platform.mac_ver()[0], python=platform.python_version())
        if compare:
            from freefall.audio import local_speech

            model = local_speech.MODELS[SPEC]
            report.update(
                onnx_sha256={name: digest for name, (_, _, digest) in model.files.items()},
                onnx_threads=min(local_speech.THREADS, os.cpu_count() or 1),
            )
        print(summary(report))
        if args.output:
            args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except TimeoutError:
        p.error("Core ML helper timed out")
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as e:
        p.error(str(e))


if __name__ == "__main__":
    main()
