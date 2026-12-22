"""A single local decoder for the Mac server. Model loading can hold the
Python interpreter lock for seconds even in a background thread. Keep that
work away from the WebSocket loop, including its Stop and connection checks.

An anonymous socket pair carries length-prefixed bytes, never pickles. Only
one request is in flight under local_speech._lock. The child exits on EOF.
"""

import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys


def _read(sock, size):
    data = bytearray()
    while len(data) < size:
        part = sock.recv(min(65536, size - len(data)))
        if not part:
            raise EOFError
        data.extend(part)
    return bytes(data)


def _send(sock, data):
    sock.sendall(struct.pack("!I", len(data)))
    sock.sendall(data)


def _receive(sock, limit):
    (length,) = struct.unpack("!I", _read(sock, 4))
    if length > limit:
        raise ValueError("Invalid speech worker packet")
    return _read(sock, length)


class SpeechWorker:
    def __init__(self, spec, root):
        self.spec = spec
        self.sock, child = socket.socketpair()
        # No owner proof or provider keys in the worker's environment.
        keep = ("HOME", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "FREEFALL_SPEECH_LANGUAGE")
        env = {k: os.environ[k] for k in keep if k in os.environ}
        env["FREEFALL_MODELS_DIR"] = str(root.resolve())
        self.sock.settimeout(60)
        try:
            with child:
                self.process = subprocess.Popen(
                    [sys.executable, "-Es", "-m", "freefall.audio.speech_worker", spec, str(child.fileno())],
                    cwd=Path(__file__).resolve().parents[2],
                    env=env,
                    pass_fds=(child.fileno(),),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            if _read(self.sock, 1) != b"R":
                raise ValueError("Invalid speech worker response")
        except BaseException:
            self.close()
            raise

    def close(self):
        self.sock.close()
        if (process := getattr(self, "process", None)) is not None:
            try:
                process.wait(timeout=0.4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    def transcribe(self, pcm, rate, language_hint):
        _send(self.sock, json.dumps([rate, language_hint]).encode())
        _send(self.sock, pcm)
        return _receive(self.sock, 1 << 20).decode()


def serve(sock, model):
    sock.sendall(b"R")
    while True:
        try:
            rate, language = json.loads(_receive(sock, 4096))
            pcm = _receive(sock, 16 << 20)
        except EOFError:
            return
        text = model.transcribe(pcm, rate, language)
        _send(sock, text.encode())
        del pcm, text


if __name__ == "__main__":
    from .local_speech import Model

    with socket.socket(fileno=int(sys.argv[2])) as channel:
        serve(channel, Model(sys.argv[1]))
