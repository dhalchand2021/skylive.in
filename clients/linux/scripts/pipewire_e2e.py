#!/usr/bin/env python3
"""Exercise the real PipeWire client using a private server and a moving test pattern."""

import json
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

CLIENTS = Path(__file__).resolve().parents[2]


def test_binary() -> str:
    # Compile before the server starts. Run only the test binary in the isolated environment.
    output = subprocess.check_output(
        [
            "cargo",
            "test",
            "--locked",
            "--offline",
            "--manifest-path",
            str(CLIENTS / "Cargo.toml"),
            "-p",
            "freefall-linux",
            "--features",
            "pipewire",
            "--test",
            "pipewire_e2e",
            "--no-run",
            "--message-format=json-render-diagnostics",
        ],
        text=True,
    )
    for line in output.splitlines():
        item = json.loads(line)
        if item.get("executable") and item["target"]["name"] == "pipewire_e2e":
            return item["executable"]
    raise RuntimeError("Cargo did not produce the PipeWire test binary")


@contextmanager
def child(env, *args):
    with subprocess.Popen(args, env=env) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()


def wait_for(process, read, description):
    deadline = time.monotonic() + 5
    while process.poll() is None and time.monotonic() < deadline:
        if result := read():
            return result
        time.sleep(0.04)
    raise RuntimeError(f"No {description} (process exit status {process.poll()})")


def run(binary, root, *, stop_server):
    # No session manager, device discovery, display or desktop bus. The only
    # source on this socket is the generator below.
    env = {
        "PATH": os.environ["PATH"],
        "HOME": root,
        "PIPEWIRE_RUNTIME_DIR": root,
        "XDG_RUNTIME_DIR": root,
        "PIPEWIRE_REMOTE": "freefall-test",
    }
    config = Path(__file__).with_name("pipewire-test.conf")

    def port(direction):
        output = subprocess.check_output(["pw-link", direction, "-I"], env=env, text=True, timeout=2)
        ids = [line.split()[0] for line in output.splitlines() if line.strip()]
        if len(ids) > 1:
            raise RuntimeError(f"Unexpected ports on the private server: {output}")
        return ids[0] if ids else None

    with child(env, "pipewire", "-c", config) as server:
        wait_for(server, (Path(root) / env["PIPEWIRE_REMOTE"]).is_socket, "private PipeWire socket")
        with child(
            env,
            "gst-launch-1.0",
            "-q",
            "videotestsrc",
            "is-live=true",
            "pattern=ball",
            "!",
            "video/x-raw,format=BGRx,width=320,height=240,framerate=10/1",
            "!",
            "pipewiresink",
            "mode=provide",
            "stream-properties=properties,node.name=test-video",
        ) as producer:
            source = wait_for(producer, lambda: port("-o"), "test video output")
            graph = json.loads(subprocess.check_output(["pw-dump"], env=env, timeout=3))
            [node] = [
                obj["id"]
                for obj in graph
                if obj["type"] == "PipeWire:Interface:Node" and obj["info"]["props"].get("node.name") == "test-video"
            ]
            env["FREEFALL_TEST_NODE"] = str(node)
            with child(env, binary, "--ignored", "--exact", "private_video_stream", "--nocapture") as check:
                sink = wait_for(check, lambda: port("-i"), "capture input")
                subprocess.run(["pw-link", source, sink], env=env, check=True, timeout=2)
                wait_for(check, (Path(root) / "stop-video").exists, "request to stop the video source")
                stopped = server if stop_server else producer
                stopped.terminate()
                stopped.wait(timeout=3)
                if check.wait(timeout=10) != 0:
                    raise RuntimeError("PipeWire capture test failed")


if __name__ == "__main__":
    executable = test_binary()
    for stop_server in (True, False):
        with tempfile.TemporaryDirectory(prefix="freefall-pw-") as directory:
            run(executable, directory, stop_server=stop_server)
