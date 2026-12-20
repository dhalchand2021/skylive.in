"""One agent acts on this computer at a time (safety/acting.py, public #63
follow-up): a second live run refuses while another one holds the lock,
however it was started."""

import asyncio
import errno
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from freefall import cli
from freefall.safety import acting
from freefall.safety.acting import AgentActing

from test_brain import make

real_lock_path = acting.lock_path  # before the per-test fixture swaps it

# These two swap or call fcntl.flock itself, so they need the POSIX module: on
# Windows acting.fcntl is None. The simulated Windows tests below stay unmarked,
# so the two refusal messages are covered on every platform.
posix_fcntl = pytest.mark.skipif(sys.platform == "win32", reason="swaps fcntl.flock")

HOLDER = """
import sys
from pathlib import Path
from freefall.safety import acting
acting.lock_path = lambda: Path(sys.argv[1])
with acting.acting():
    print("held", flush=True)
    sys.stdin.read()
"""


def test_a_second_holder_is_refused_and_the_lock_is_let_go():
    with acting.acting():
        with pytest.raises(AgentActing, match="Another Freefall agent is acting"):
            with acting.acting():
                pass
    with acting.acting():
        pass


def test_another_process_holds_it_until_it_dies():
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(acting.lock_path())],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(AgentActing):
            with acting.acting():
                pass
    finally:
        holder.kill()  # no clean exit: the OS lets go of the lock
        holder.wait(10)
    with acting.acting():
        pass


def test_the_lock_is_fixed_per_user_not_per_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert real_lock_path() == tmp_path / ".freefall" / "acting.lock"


def test_a_live_run_refuses_while_another_agent_acts():
    brain, _, backend, _ = make('click 10 10\ndone "x"\n', dry_run=False, app_response_timeout_s=0.01)
    with acting.acting():
        with pytest.raises(AgentActing):
            asyncio.run(brain.run("click it"))
    assert backend.posted == []


def test_a_live_run_holds_the_lock_while_it_acts():
    seen = []
    brain, _, _, _ = make('click 10 10\ndone "x"\n', dry_run=False, app_response_timeout_s=0.01)
    execute = brain.executor.execute

    async def check_then_execute(cmd, frame):
        try:
            with acting.acting():
                seen.append("free")
        except AgentActing:
            seen.append("held")
        return await execute(cmd, frame)

    brain.executor.execute = check_then_execute
    asyncio.run(brain.run("click it"))
    assert seen and set(seen) == {"held"}, seen
    with acting.acting():
        pass  # let go once the run ended


@pytest.mark.parametrize("cfg", [{"dry_run": True}, {"dry_run": False, "guide": True}])
def test_dry_run_and_guide_do_not_take_it(cfg):
    brain, _, _, _ = make('done "x"\n', app_response_timeout_s=0.01, **cfg)
    with acting.acting():
        asyncio.run(brain.run("look"))


def test_an_unwritable_home_refuses_with_a_plain_message(tmp_path, monkeypatch, capsys):
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the lock folder would go")
    monkeypatch.setattr(acting, "lock_path", lambda: blocked / acting.FILE_NAME)
    with pytest.raises(acting.LockUnavailable, match="cannot create its acting lock"):
        with acting.acting():
            pass

    async def refused(args, cfg):
        with acting.acting():
            pass

    monkeypatch.setattr(cli, "_run_async", refused)
    args = cli.build_parser().parse_args(["run", "--text", "x", "--provider", "fake:s"])
    assert cli.cmd_run(args) == 2
    err = capsys.readouterr().err
    assert "home folder is writable" in err and "Traceback" not in err


def test_insert_says_another_agent_is_acting():
    from test_server import client, send, until

    async def run():
        async with client("background") as (ws, s):
            with acting.acting():
                await send(ws, "answer.insert", text="hello")
                assert "acting on this computer" in (await until(ws, "error", code="agent_acting"))["message"]
                # The app still gets the insert error that closes its "Inserting" note.
                await until(ws, "error", code="insert")
                assert await asyncio.wait_for(s.job, 3) == []
                assert not s.acted

    asyncio.run(run())


def test_a_routine_replay_takes_it_before_it_dispatches():
    # A saved routine's replay dispatches lines itself, outside Brain.run.
    from types import SimpleNamespace

    from freefall.server import routines

    dispatched = []

    async def dispatch(*a):
        dispatched.append(a)

    brain = SimpleNamespace(acting=acting.acting, _dispatch=dispatch)
    with acting.acting():
        with pytest.raises(AgentActing):
            asyncio.run(routines.replay(brain, SimpleNamespace(request="x", steps=[])))
    assert dispatched == []


def test_the_cli_says_why_it_refused(monkeypatch, capsys):
    async def refused(args, cfg):
        raise AgentActing()

    monkeypatch.setattr(cli, "_run_async", refused)
    args = cli.build_parser().parse_args(["run", "--text", "x", "--provider", "fake:s"])
    assert cli.cmd_run(args) == 2
    assert "Another Freefall agent is acting" in capsys.readouterr().err


@posix_fcntl
def test_a_filesystem_that_cannot_lock_refuses_in_plain_words(monkeypatch, capsys):
    # A home folder on a network share with locking turned off raises ENOLCK,
    # which is not "another run holds it": the run has to refuse, and say why,
    # instead of failing with a traceback nobody can act on.
    acted = []

    def no_locks(fd, op):
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(acting.fcntl, "flock", no_locks)
    with pytest.raises(acting.LockUnavailable, match="cannot lock its acting file"):
        with acting.acting():
            acted.append(True)
    assert acted == []  # nothing acted without the lock

    async def refused(args, cfg):
        with acting.acting():
            pass

    monkeypatch.setattr(cli, "_run_async", refused)
    args = cli.build_parser().parse_args(["run", "--text", "x", "--provider", "fake:s"])
    assert cli.cmd_run(args) == 2
    err = capsys.readouterr().err
    assert "can hold file locks" in err and "Traceback" not in err


@posix_fcntl
def test_an_interrupted_lock_call_is_tried_again(monkeypatch):
    # flock gives up with EINTR when a signal arrives; the lock is free, so a
    # second call takes it. Refusing there would blame the user's folder.
    calls = []
    real_flock = acting.fcntl.flock

    def interrupted_once(fd, op):
        calls.append(op)
        if len(calls) == 1:
            raise OSError(errno.EINTR, "Interrupted system call")
        return real_flock(fd, op)

    monkeypatch.setattr(acting.fcntl, "flock", interrupted_once)
    with acting.acting():
        pass
    assert len(calls) == 2


def test_the_mcp_control_endpoint_says_another_agent_is_acting():
    # An MCP client asks the brain to act while another run holds the lock.
    # AgentActing is a ValueError so the control endpoint answers with its
    # words; any other exception there becomes "control request failed",
    # which tells the caller nothing about the other agent.
    from test_server import frame, send, until
    from ws_test_server import APP_OWNER_TOKEN, owner_fields, socket_dir, ws_connection

    from freefall.config import Config
    from freefall.server import Hub

    class Writer:
        def __init__(self):
            self.out = b""

        def write(self, data):
            self.out += data

        async def drain(self):
            pass

        def close(self):
            pass

    async def control(hub, **req):
        reader = asyncio.StreamReader()
        reader.feed_data(json.dumps(req).encode() + b"\n")
        reader.feed_eof()
        writer = Writer()
        await hub.control(reader, writer)
        return json.loads(writer.out)

    async def run():
        hub = Hub(Config(provider="fake", decider="fake", stt="fake:search"), owner_token=APP_OWNER_TOKEN)
        with socket_dir() as tmp:
            async with ws_connection(hub.websocket, tmp + "/ws") as ws:
                await send(ws, "session.create", mode="background", modes=["dry-run", "background"], **owner_fields())
                await until(ws, "session.created", brain="freefall/0.2")
                await ws.send(frame())
                await send(ws, "media.frame.meta", seq=17, display=7)
                session = next(iter(hub.sessions))
                await session.ring.wait_first()
                with acting.acting():
                    answer = await control(hub, op="act", lines=["click 10 10"])
        return answer

    assert asyncio.run(run()) == {"error": acting.MESSAGE}


class FakeMsvcrt:
    """The Windows lock calls, modelled: `locking` locks nbytes from the file
    position and leaves the position after them, unlocking a region that is
    not locked is an error as it is on Windows, and a region another process
    holds is EACCES. `refuse` makes the call fail some other way."""

    LK_NBLCK = 2
    LK_UNLCK = 0

    def __init__(self, refuse: OSError | None = None):
        self.locked: set[int] = set()
        self.calls: list[tuple[int, int]] = []  # (file position, mode)
        self.refuse = refuse

    def locking(self, fd: int, mode: int, nbytes: int) -> None:
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        self.calls.append((pos, mode))
        if mode != self.LK_UNLCK and self.refuse is not None:
            raise self.refuse
        region = set(range(pos, pos + nbytes))
        if mode == self.LK_UNLCK:
            if not region <= self.locked:
                raise OSError(errno.EACCES, "the region is not locked")
            self.locked -= region
            return
        if region & self.locked:
            raise OSError(errno.EACCES, "the region is already locked")
        self.locked |= region
        os.lseek(fd, pos + nbytes, os.SEEK_SET)  # the position follows the lock


def test_windows_lock_is_taken_and_let_go_at_the_same_byte(monkeypatch):
    # msvcrt.locking locks from the file position, so the unlock has to seek
    # back to the byte the lock was taken at: the lock moved the position on,
    # and a second run would find the first one's byte still locked.
    fake = FakeMsvcrt()
    monkeypatch.setattr(acting, "fcntl", None)
    monkeypatch.setattr(acting, "msvcrt", fake)
    for _ in range(3):
        with acting.acting():
            assert fake.locked == {0}
    assert fake.locked == set()
    assert {pos for pos, _ in fake.calls} == {0}, fake.calls
    assert [mode for _, mode in fake.calls] == [fake.LK_NBLCK, fake.LK_UNLCK] * 3


def test_windows_refuses_while_another_run_holds_it(monkeypatch):
    fake = FakeMsvcrt()
    monkeypatch.setattr(acting, "fcntl", None)
    monkeypatch.setattr(acting, "msvcrt", fake)
    with acting.acting():
        with pytest.raises(AgentActing, match="Another Freefall agent is acting"):
            with acting.acting():
                pass
    assert fake.locked == set()


def test_a_windows_handle_that_cannot_be_locked_says_so(monkeypatch, capsys):
    # Only EACCES means another run holds the byte. A handle the system will
    # not lock at all used to be reported as another agent acting, which
    # sends the user to stop a run that is not there.
    fake = FakeMsvcrt(refuse=OSError(errno.EBADF, "Bad file descriptor"))
    monkeypatch.setattr(acting, "fcntl", None)
    monkeypatch.setattr(acting, "msvcrt", fake)
    acted = []
    with pytest.raises(acting.LockUnavailable, match="cannot lock its acting file"):
        with acting.acting():
            acted.append(True)
    assert acted == []

    async def refused(args, cfg):
        with acting.acting():
            pass

    monkeypatch.setattr(cli, "_run_async", refused)
    args = cli.build_parser().parse_args(["run", "--text", "x", "--provider", "fake:s"])
    assert cli.cmd_run(args) == 2
    err = capsys.readouterr().err
    assert "can hold file locks" in err and "Traceback" not in err
