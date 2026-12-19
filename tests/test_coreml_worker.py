"""The local speech transport with a real child process and no models."""

import gc
import sys
import time
from pathlib import Path

import pytest

from freefall.audio import coreml_worker as coreml

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the Core ML helper uses POSIX file descriptors")


def helper(tmp_path, code):
    # Stand in for the executable with Python, and the models folder with a script.
    script = tmp_path / "fake helper.py"
    script.write_text("import json, os, sys, time\n" + code, encoding="utf-8")
    return coreml.Worker(Path(sys.executable), script)


def test_one_process_serves_both_frame_limits_and_exits_on_eof(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must not be inherited")
    worker = helper(
        tmp_path,
        """
assert sys.argv[1:] == ["--prime"]
assert "OPENAI_API_KEY" not in os.environ
for size, text in [(4800, ""), (720000, "café")]:
    assert int.from_bytes(sys.stdin.buffer.read(4), "little") == size
    assert sys.stdin.buffer.read(size) == b"x" * size
    reply = json.dumps({"text": text, "cpuNS": 12}, ensure_ascii=False).encode()
    os.write(1, reply[:5])
    os.write(1, reply[5:] + b"\\n")
assert sys.stdin.buffer.read() == b""
""",
    )
    try:
        for size in (4798, 4801, 720002):
            with pytest.raises(coreml.WorkerError):
                worker.transcribe(bytes(size))
        assert worker.transcribe(b"x" * 4800) == ""
        assert worker.transcribe(b"x" * 720000) == "café"
    finally:
        worker.close()
    worker.close()
    assert worker._process.returncode == 0


def test_missing_helper(tmp_path):
    with pytest.raises(coreml.WorkerError):
        coreml.Worker(tmp_path / "absent", tmp_path)


def test_requires_native_rate():
    assert coreml.supports(bytes(4800), 24_000)
    assert not coreml.supports(bytes(4800), 16_000)


@pytest.mark.parametrize(
    "reply",
    [b"", b"bad\n", b'{"text":"cut"}', b'{"text":false}\n', b'{"text":"\xff"}\n', b"{}\n{}\n", b"x" * 65536],
    ids=["eof", "invalid-json", "missing-newline", "wrong-type", "invalid-utf8", "extra-line", "oversized"],
)
def test_rejects_bad_reply_and_reaps_child(tmp_path, reply):
    worker = helper(tmp_path, f"sys.stdin.buffer.read(4804)\nsys.stdout.buffer.write({reply!r})")
    with pytest.raises(coreml.WorkerError):
        worker.transcribe(bytes(4800))
    assert worker._process.returncode is not None


@pytest.mark.parametrize("size", [4800, 720000])
def test_stalled_read_or_write_times_out_and_reaps_child(tmp_path, monkeypatch, size):
    monkeypatch.setattr(coreml, "_STARTUP_TIMEOUT", 0.1)
    worker = helper(tmp_path, "time.sleep(10)")
    start = time.monotonic()
    with pytest.raises(coreml.WorkerError):
        worker.transcribe(bytes(size))
    assert time.monotonic() - start < 5
    assert worker._process.returncode is not None


def test_slow_reply_cannot_reset_the_deadline_on_each_chunk(tmp_path, monkeypatch):
    monkeypatch.setattr(coreml, "_TIMEOUT", 0.1)
    worker = helper(
        tmp_path,
        """
sys.stdin.buffer.read(4804)
print(json.dumps({"text": "first"}), flush=True)
sys.stdin.buffer.read(4804)
for _ in range(20):
    os.write(1, b" ")
    time.sleep(0.02)
print(json.dumps({"text": "late"}), flush=True)
""",
    )
    assert worker.transcribe(bytes(4800)) == "first"
    with pytest.raises(coreml.WorkerError):
        worker.transcribe(bytes(4800))
    assert worker._process.returncode is not None


def test_dropping_a_worker_also_reaps_the_child(tmp_path):
    worker = helper(tmp_path, "sys.stdin.buffer.read()")
    process = worker._process
    del worker
    gc.collect()
    assert process.returncode is not None
