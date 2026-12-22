"""Optional check from a read-only DMG. Use only a model already installed on this Mac."""

import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from websockets.exceptions import ConnectionClosedError
from websockets.sync.client import connect

from freefall import cli
from freefall.audio import local_speech as speech


def probe(port):
    # Run beside the real server. Require the whole round trip to happen
    # inside preload, before the worker reports its model is ready.
    while not speech._lock.locked():
        time.sleep(0.005)
    while speech._model is None:
        start = time.monotonic()
        try:
            with connect(f"ws://127.0.0.1:{port}/v1/freefall-probe", proxy=None, open_timeout=1, close_timeout=1) as ws:
                ws.recv(timeout=1)
                raise RuntimeError("unexpected reply to connection check")
        except ConnectionRefusedError:
            time.sleep(0.01)
            continue
        except ConnectionClosedError as exc:
            if not exc.rcvd or exc.rcvd.code != 1008 or exc.rcvd.reason != "expected /v1/session":
                raise
            elapsed = time.monotonic() - start
            if elapsed < 1 and speech._model is None and speech._lock.locked():
                print(f"  connection check during preload: {elapsed * 1000:.1f} ms", flush=True)
                return
            break
    raise RuntimeError("no connection check completed during preload")


def observe(port):
    try:
        probe(port)
        with speech._lock:  # preload has returned, including the worker's ready byte
            worker = speech._model
            if not isinstance(worker, speech.SpeechWorker) or worker.process.poll() is not None:
                raise RuntimeError("no live speech worker (in-process fallback?)")
            result = str(worker.process.pid)
    except Exception as exc:
        result = f"speech check failed: {exc}"
    Path("result.tmp").write_text(result)
    os.replace("result.tmp", "result")


def check(model):
    if model not in speech.MODELS:
        raise SystemExit("choose a supported local speech model")
    if why := speech.problem(model):
        raise SystemExit(why)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    with tempfile.TemporaryDirectory(dir="/tmp") as home:
        env = dict(
            HOME=home,
            PATH="/bin:/sbin",
            FREEFALL_MODELS_DIR=str(speech.models_root().resolve()),
            FREEFALL_EXIT_WITH_APP="1",
            HF_HUB_OFFLINE="1",
        )
        args = [sys.executable, "-I", str(Path(__file__).resolve()), model, str(port)]
        with subprocess.Popen(args, env=env, cwd=home, stdin=subprocess.PIPE) as server:
            ready = Path(home) / "result"
            deadline = time.monotonic() + 60
            try:
                while not ready.exists():
                    if server.poll() is not None or time.monotonic() >= deadline:
                        raise SystemExit("no verified speech worker")
                    time.sleep(0.02)
                result = ready.read_text()
                if not result.isdecimal():
                    raise SystemExit(result)
                pid = int(result)
                print(f"  server {server.pid}, speech worker {pid}", flush=True)
                os.kill(pid, 0)
                server.stdin.close()  # same EOF as the app closing its pipe
                if server.wait(timeout=5) != -signal.SIGTERM:
                    raise SystemExit("unexpected server exit")
            finally:
                if server.poll() is None:
                    server.kill()
        for _ in range(100):
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                print("  worker exited after the app disconnected")
                return
            time.sleep(0.05)
        raise SystemExit("speech worker is still running")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        check(sys.argv[1])
    else:
        spec, number = sys.argv[1:]
        threading.Thread(target=observe, args=(number,), daemon=True).start()
        sys.exit(
            cli.main(["serve", "--host", "127.0.0.1", "--port", number, "--app-provider", "fake:demo", "--stt", spec])
        )
