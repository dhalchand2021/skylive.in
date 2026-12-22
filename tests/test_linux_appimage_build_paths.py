"""Exercise the AppImage build path scan with an offline staged payload."""

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="AppImage packaging uses GNU tools")
PACKAGING = Path(__file__).resolve().parents[1] / "clients/linux/packaging"


def stage_build(root, client_contents):
    packaging = root / "clients/linux/packaging"
    shutil.copytree(PACKAGING, packaging)
    cache = root / ".scratch/appimage/cache"
    cache.mkdir(parents=True)
    client = root / "client-fixture"
    client.write_bytes(b"\x00" + client_contents + b"\x00")

    python = root / "python"
    (python / "bin").mkdir(parents=True)
    interpreter = python / "bin/python3"
    interpreter.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    interpreter.chmod(0o755)
    site = python / "lib/python3.12/site-packages"
    (site / "freefall").mkdir(parents=True)
    (site / "freefall-fixture.dist-info").mkdir()
    with tarfile.open(cache / "python.tar.gz", "w:gz") as archive:
        archive.add(python, arcname="python")
    (cache / "tool").write_text('#!/bin/bash\ntouch "${@: -1}"\n', encoding="utf-8")
    (cache / "runtime").write_bytes(b"fixture runtime")

    script = packaging / "build-appimage.sh"
    text = script.read_text(encoding="utf-8")
    for pin, name in (("PYTHON", "python.tar.gz"), ("TOOL", "tool"), ("RUNTIME", "runtime")):
        digest = hashlib.sha256((cache / name).read_bytes()).hexdigest()
        text, count = re.subn(rf'^{pin}="[^"]+"$', f'{pin}="{name}|unused|{digest}"', text, flags=re.MULTILINE)
        assert count == 1
    script.write_text(text, encoding="utf-8")

    setup = root / "build-fixtures.sh"
    setup.write_text(
        """uname() { case "$1" in -s) echo Linux ;; -m) echo x86_64 ;; *) return 2 ;; esac; }
cargo() {
    mkdir -p "$CARGO_TARGET_DIR/release"
    cp "$CLIENT_FIXTURE" "$CARGO_TARGET_DIR/release/freefall-linux"
}
curl() { echo 'unexpected download' >&2; return 1; }
""",
        encoding="utf-8",
    )
    return script, {"BASH_ENV": str(setup), "CLIENT_FIXTURE": str(client)}


@pytest.mark.parametrize(
    ("home", "payload", "status"),
    [
        ("/root", "/org/a11y/atspi/accessible/root", 0),
        ("/root", "/root", 1),
        ("/root", "/org/a11y/atspi/accessible/root\x00/root", 1),
        ("/root", 'directory="/root"', 1),
        ("/root", "file:///root", 1),
        ("/root", "/rooted", 0),
        ("/root", "/root/.cargo/registry/src/fixture.rs", 1),
        ("/root", "{checkout}", 1),
        ("/root", "{checkout}/clients/linux/src/main.rs", 1),
        ("/home/build.user", "/home/build.user", 1),
        ("/home/build.user", "/home/build.user/src/fixture.rs", 1),
        ("/home/build.user", "/home/buildXuser/src/fixture.rs", 0),
    ],
)
def test_appimage_path_scan(tmp_path, home, payload, status):
    root = tmp_path / "checkout"
    script, vars_for_build = stage_build(root, payload.format(checkout=root).encode())
    env = {**os.environ, **vars_for_build, "HOME": home}
    done = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, timeout=20)

    assert done.returncode == status, done.stdout + done.stderr
    assert ("build machine paths found" in done.stderr) == (status == 1)
    assert (root / ".scratch/appimage/Freefall-x86_64.AppImage").is_file() == (status == 0)
