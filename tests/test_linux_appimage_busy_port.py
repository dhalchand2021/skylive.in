"""A non-Freefall program on 8765 moves the AppImage's brain to the next free port."""

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="the AppImage launcher runs on Linux")

APP_RUN = Path(__file__).resolve().parents[1] / "clients/linux/packaging/AppRun"

CHILD = """\
import os
import signal
import sys
from pathlib import Path

state = Path(os.environ["TEST_APPDIR"])
args = sys.argv[1:]
text = "\\n".join(args)

if "import secrets" in text:
    print("0" * 64)
    sys.exit(0)

held = {}
for item in os.environ.get("TEST_HELD", "").split(","):
    if item:
        port, _, kind = item.partition(":")
        held[int(port)] = kind or "other"

if "freefall-probe" in text:
    sys.exit(0 if held.get(int(args[-1])) == "freefall" else 1)

if "connect_ex" in text:
    port = int(args[-1])
    ready = state / "brain.port"
    sys.exit(0 if port in held or (ready.exists() and ready.read_text() == str(port)) else 1)

if "freefall.cli" in text:
    (state / "brain.argv").write_text("\\n".join(args))
    (state / "brain.token").write_text(os.environ.get("FREEFALL_OWNER_TOKEN", ""))
    (state / "brain.brain").write_text(os.environ.get("FREEFALL_OWNER_BRAIN", ""))
    if os.environ.get("TEST_BRAIN_FAIL"):
        sys.exit(1)
    port = args[args.index("--port") + 1] if "--port" in args else "8765"
    (state / "brain.port").write_text(port)
    signal.pause()

sys.exit(1)
"""

CLIENT = """#!/bin/sh
: > "$TEST_APPDIR/client.args"
for a in "$@"; do printf '%s\\n' "$a" >> "$TEST_APPDIR/client.args"; done
printf '%s' "${FREEFALL_OWNER_BRAIN-}" > "$TEST_APPDIR/client.brain"
printf '%s' "${FREEFALL_OWNER_TOKEN-}" > "$TEST_APPDIR/client.token"
exit "${TEST_EXIT:-0}"
"""


@pytest.fixture
def appdir(tmp_path):
    shutil.copy2(APP_RUN, tmp_path / "AppRun")
    (tmp_path / "child.py").write_text(CHILD)
    python = (
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(tmp_path / "child.py"))} "$@"\n'
    )
    for name, script in (
        ("python/bin/python3", python),
        ("usr/bin/freefall-linux", CLIENT),
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True)
        path.write_text(script)
        path.chmod(0o755)
    return tmp_path


def run(appdir, *args, held="", extra=None):
    env = {**os.environ, "TEST_APPDIR": str(appdir), "TEST_HELD": held}
    env.pop("FREEFALL_OWNER_TOKEN", None)
    env.pop("FREEFALL_OWNER_BRAIN", None)
    env.pop("TEST_BRAIN_FAIL", None)
    if extra:
        env.update(extra)
    return subprocess.run(
        [appdir / "AppRun", *args],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
    )


def test_free_port_starts_the_brain_on_8765_with_unchanged_client_args(appdir):
    done = run(appdir, "--text", "hi")
    assert done.returncode == 0, done.stderr
    assert "--port" not in (appdir / "brain.argv").read_text().splitlines()
    assert "another program (not a Freefall brain)" not in done.stderr
    assert (appdir / "client.args").read_text().splitlines() == ["--text", "hi"]
    brain_url = "ws://127.0.0.1:8765/v1/session"
    assert (appdir / "client.brain").read_text() == brain_url
    assert (appdir / "brain.brain").read_text() == brain_url
    token = (appdir / "brain.token").read_text()
    assert token == "0" * 64
    assert (appdir / "client.token").read_text() == token


def test_a_non_freefall_program_on_8765_moves_the_brain_to_8766(appdir):
    done = run(appdir, "--text", "hi", held="8765:other")
    assert done.returncode == 0, done.stderr
    brain_args = (appdir / "brain.argv").read_text().splitlines()
    assert brain_args[brain_args.index("--port") + 1] == "8766"
    brain_url = "ws://127.0.0.1:8766/v1/session"
    assert (appdir / "client.args").read_text().splitlines() == [
        "--text",
        "hi",
        "--brain",
        brain_url,
    ]
    assert (appdir / "client.brain").read_text() == brain_url
    assert (appdir / "brain.brain").read_text() == brain_url
    token = (appdir / "brain.token").read_text()
    assert token == "0" * 64
    assert (appdir / "client.token").read_text() == token
    assert (
        "Port 8765 is used by another program (not a Freefall brain), "
        "so Freefall's brain listens on 8766 this time."
    ) in done.stderr


def test_a_running_freefall_brain_on_8765_is_used_unverified(appdir):
    done = run(
        appdir,
        "--text",
        "hi",
        held="8765:freefall",
        extra={"FREEFALL_OWNER_TOKEN": "stale" * 8, "FREEFALL_OWNER_BRAIN": "ws://127.0.0.1:8765/v1/session"},
    )
    assert done.returncode == 0, done.stderr
    assert not (appdir / "brain.argv").exists()
    assert (appdir / "client.args").read_text().splitlines() == ["--text", "hi"]
    assert (appdir / "client.brain").read_text() == ""
    assert (appdir / "client.token").read_text() == ""


def test_all_ports_taken_exits_1_and_starts_nothing(appdir):
    held = ",".join(f"{port}:other" for port in range(8765, 8776))
    done = run(appdir, held=held)
    assert done.returncode == 1
    lines = done.stderr.strip().splitlines()
    assert len(lines) == 1
    assert "another program (not a Freefall brain)" in lines[0]
    assert "8766 to 8775" in lines[0]
    assert not (appdir / "brain.argv").exists()
    assert not (appdir / "client.args").exists()


def test_brain_failing_to_start_on_the_moved_port_is_reported(appdir):
    done = run(appdir, "--text", "hi", held="8765:other", extra={"TEST_BRAIN_FAIL": "1"})
    assert done.returncode == 1
    assert "the brain did not start" in done.stderr
    brain_args = (appdir / "brain.argv").read_text().splitlines()
    assert brain_args[brain_args.index("--port") + 1] == "8766"
    assert not (appdir / "client.args").exists()


DEFAULT_BRAIN = "ws://127.0.0.1:8765/v1/session"
OTHER_BRAIN = "ws://10.0.0.5:9000/v1/session"


def test_explicit_other_brain_skips_the_bundle_even_when_8765_is_occupied(appdir):
    done = run(
        appdir,
        "--text",
        "hi",
        "--brain",
        OTHER_BRAIN,
        held="8765:other",
        extra={"FREEFALL_OWNER_TOKEN": "stale" * 8, "FREEFALL_OWNER_BRAIN": OTHER_BRAIN},
    )
    assert done.returncode == 0, done.stderr
    assert not (appdir / "brain.argv").exists()
    assert (appdir / "client.args").read_text().splitlines() == ["--text", "hi", "--brain", OTHER_BRAIN]
    assert (appdir / "client.brain").read_text() == ""
    assert (appdir / "client.token").read_text() == ""
    assert "another program (not a Freefall brain)" not in done.stderr


def test_explicit_other_brain_skips_the_bundle_when_8765_is_free(appdir):
    done = run(appdir, "--brain", OTHER_BRAIN)
    assert done.returncode == 0, done.stderr
    assert not (appdir / "brain.argv").exists()
    assert (appdir / "client.args").read_text().splitlines() == ["--brain", OTHER_BRAIN]
    assert (appdir / "client.brain").read_text() == ""
    assert (appdir / "client.token").read_text() == ""


def test_explicit_default_brain_moves_to_8766_and_fallback_wins(appdir):
    done = run(appdir, "--brain", DEFAULT_BRAIN, "--text", "hi", held="8765:other")
    assert done.returncode == 0, done.stderr
    brain_args = (appdir / "brain.argv").read_text().splitlines()
    assert brain_args[brain_args.index("--port") + 1] == "8766"
    brain_url = "ws://127.0.0.1:8766/v1/session"
    args = (appdir / "client.args").read_text().splitlines()
    assert args == ["--brain", DEFAULT_BRAIN, "--text", "hi", "--brain", brain_url]
    assert args[-2:] == ["--brain", brain_url]
    assert (appdir / "client.brain").read_text() == brain_url
    assert (appdir / "brain.brain").read_text() == brain_url
    token = (appdir / "brain.token").read_text()
    assert token == "0" * 64
    assert (appdir / "client.token").read_text() == token
    assert "Freefall's brain listens on 8766 this time." in done.stderr


def test_explicit_default_brain_uses_a_running_freefall_brain_without_token(appdir):
    done = run(
        appdir,
        "--brain",
        DEFAULT_BRAIN,
        "--text",
        "hi",
        held="8765:freefall",
        extra={"FREEFALL_OWNER_TOKEN": "stale" * 8, "FREEFALL_OWNER_BRAIN": DEFAULT_BRAIN},
    )
    assert done.returncode == 0, done.stderr
    assert not (appdir / "brain.argv").exists()
    assert (appdir / "client.args").read_text().splitlines() == [
        "--brain",
        DEFAULT_BRAIN,
        "--text",
        "hi",
    ]
    assert (appdir / "client.brain").read_text() == ""
    assert (appdir / "client.token").read_text() == ""


def test_last_brain_argument_wins_in_scan(appdir):
    done = run(
        appdir,
        "--brain",
        OTHER_BRAIN,
        "--text",
        "hi",
        "--brain",
        DEFAULT_BRAIN,
        held="8765:other",
    )
    assert done.returncode == 0, done.stderr
    brain_url = "ws://127.0.0.1:8766/v1/session"
    assert (appdir / "client.args").read_text().splitlines() == [
        "--brain",
        OTHER_BRAIN,
        "--text",
        "hi",
        "--brain",
        DEFAULT_BRAIN,
        "--brain",
        brain_url,
    ]
    assert (appdir / "client.brain").read_text() == brain_url


def test_last_brain_argument_wins_in_scan_for_explicit_other(appdir):
    done = run(appdir, "--brain", DEFAULT_BRAIN, "--brain", OTHER_BRAIN, held="8765:other")
    assert done.returncode == 0, done.stderr
    assert not (appdir / "brain.argv").exists()
    assert (appdir / "client.args").read_text().splitlines() == [
        "--brain",
        DEFAULT_BRAIN,
        "--brain",
        OTHER_BRAIN,
    ]


def test_missing_brain_value_is_left_to_the_client(appdir):
    done = run(appdir, "--text", "hi", "--brain")
    assert done.returncode == 0, done.stderr
    assert not (appdir / "brain.argv").exists()
    assert (appdir / "client.args").read_text().splitlines() == ["--text", "hi", "--brain"]
