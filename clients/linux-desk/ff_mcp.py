#!/usr/bin/env python3
"""freefall-agent: lets any coding agent use FreeFall's own desktop (apps, files, the signed-in browser).

  freefall-agent mcp                     MCP server on stdin/stdout (run it over ssh from another machine:
                                         no port is opened, whoever may ssh in may use it)
  freefall-agent do "TASK"               FreeFall does the whole task itself and reports
  freefall-agent see [FILE.jpg]          windows + screenshot
  freefall-agent act '[{"action":...}]'  click/type/key/scroll/drag, coordinates in screenshot pixels
  freefall-agent open APP|URL
  freefall-agent web ...                 exact browser control by element (open, snap, click, fill, text ...)
  freefall-agent logins                  take over new sign-ins from the owner's Chrome now
  freefall-agent browser                 start the main desktop's Chrome if it is not running
  freefall-agent desks                   which agent has which desktop

Every MCP client gets a desktop of its own with its first call (ff_desks.py); the command line works on the main one.
One desktop = one mouse and keyboard, so whoever uses it takes turns (Seat). The owner outranks everyone: while the user
works inside the picture a running task pauses, and the user's stop button ends it.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import importlib.util
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
OWNER_PAUSE = 2.5  # s after the owner's last input in the picture
SEAT_WAIT = 240.0
INSTRUCTIONS = (
    "FreeFall is a fast computer-use agent on Linux desktops of its own. You have one to yourself: your first call opens it, "
    "other agents have theirs and cannot disturb you, only the home folder is shared. When you are finished, free it with "
    "freefall_desk done: there are only a few, and others may be waiting. You plan and check; "
    "FreeFall's own model does all the clicking and typing. For anything complex: plan it as short steps that each leave a "
    "visible result, give FreeFall one step at a time with freefall_task, then check that result yourself: look at the "
    "returned screenshot (freefall_see for a fresh one), read pages with freefall_web text, read saved files. Not right or "
    "not complete: say exactly what is wrong in another freefall_task and check again. FreeFall saying it is done is not "
    "proof. Report success only for what you checked. For anything on a website, above all where the owner must be signed in, "
    "use freefall_web: it needs no desktop and works in tabs of your own in the one Chrome the user signs in to. A site that asks "
    "for a sign-in there: say which one, the user signs in once in the FreeFall window and it stays."
)


class SeatInbox:
    """What the owner types in the FreeFall window to the agent at work on this desktop (like ff_llm.Inbox, across processes)."""

    def __init__(self, path: Path):
        self.path, self.heard = path, []

    def put(self, text: str) -> None:
        with open(self.path, "a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            fh.write(json.dumps(text) + "\n")

    def pending(self) -> bool:
        try:
            return self.path.stat().st_size > 0
        except OSError:
            return False

    def take(self) -> list:
        if not self.pending():
            return []
        with open(self.path, "r+") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX)
            out = [json.loads(line) for line in fh.read().splitlines()]
            fh.truncate(0)
        self.heard += out
        return out


class Seat:
    """Whose turn it is on one desktop, shared by the FreeFall window and every agent process."""

    def __init__(self, runtime: str, no: int = 0):
        import ff_desks

        self.dir = ff_desks.folder(runtime, no)
        self.lock_file, self.who_file = self.dir / "lock", self.dir / "who"
        self.owner_file, self.stop_file = self.dir / "owner", self.dir / "stop"
        self.since = 0.0

    @contextlib.contextmanager
    def take(self, who: str, wait: float = SEAT_WAIT, on_wait=None, give_up=lambda: False):
        with open(self.lock_file, "a") as lock:
            end, told = time.monotonic() + wait, False
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    holder = (self.busy() or {}).get("who", "someone else")
                    if time.monotonic() >= end or give_up():
                        raise RuntimeError(f"FreeFall's desktop is in use: {holder}") from None
                    if on_wait and not told:
                        told = True
                        on_wait(holder)
                    time.sleep(0.05)
            self.since = time.time()
            self.inbox().path.unlink(missing_ok=True)  # words for an earlier task
            self.who_file.write_text(json.dumps({"who": who[:200], "pid": os.getpid(), "since": self.since}))
            try:
                yield self
            finally:
                self.who_file.unlink(missing_ok=True)

    def busy(self) -> dict | None:
        """Who has it now; None when free. The lock decides, the file only names them (a crash leaves it behind)."""
        with open(self.lock_file, "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return None
            except BlockingIOError:
                pass
        try:
            return json.loads(self.who_file.read_text())
        except (OSError, ValueError):
            return {"who": "someone else"}

    def inbox(self) -> SeatInbox:
        return SeatInbox(self.dir / "said")

    @staticmethod
    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    def touch_owner(self) -> None:
        self.owner_file.touch()

    def held(self) -> bool:
        return time.time() - self._mtime(self.owner_file) < OWNER_PAUSE

    def request_stop(self) -> None:
        self.stop_file.write_text(str(time.time()))

    def stopped(self) -> bool:
        try:
            return float(self.stop_file.read_text()) >= self.since > 0
        except (OSError, ValueError):
            return False


class AssistantHost:
    """The real thing: the assistant's own tools, pointed at FreeFall's desktop."""

    def __init__(self, config: Path = HERE / "assistant.json"):
        sys.path.insert(0, str(HERE))
        spec = importlib.util.spec_from_file_location("freefall_assistant", HERE / "freefall-assistant.py")
        self.app = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = self.app  # dataclasses look their module up here
        spec.loader.exec_module(self.app)
        self.cfg = self.app.load_config(config)
        self.app.widen_data_dirs()
        self.web_cmd = [os.path.expanduser(a) for a in self.cfg.get("web_cmd") or []]
        if not self.web_cmd or not Path(self.web_cmd[-1]).exists():
            self.web = None
        self.direct_control = bool(self.cfg.get("agents_may_click"))
        self._agent = None
        self.history: list = []

    def use(self, no: int) -> None:
        """From here on everything happens on desktop no."""
        import ff_vdesk

        ff_vdesk.use(no)
        self._agent = None
        self.app.use_desk(None, required=True)
        self.app._OPENED.clear()

    def ready(self) -> None:
        if self._agent is None or not self.app.desk_current():  # it may have been restarted since the last call
            import ff_agent
            import ff_desktop
            import ff_gate

            self.app.start_desk()
            self._agent = ff_agent.Agent(
                call=ff_desktop.gio_bus_call(self.app.session_env()),
                chat=None,
                refine=False,
                open_app=self.open,
                hold=lambda: False,
                gate=ff_gate.from_config(self.cfg, None),
            )

    def task(self, text: str, progress, should_stop, hold, inbox=None) -> dict:
        def step(info: dict) -> None:
            self.app.journal_write("step", {k: info.get(k) for k in ("step", "saw", "actions", "result")})
            progress(info)

        ctx = {
            "index": self.app.app_index(),
            "progress": step,
            "should_stop": should_stop,
            "hold": hold,
            **({"inbox": inbox} if inbox else {}),
            "confirm": None,
        }  # nobody at the window to ask: what needs a yes is not done
        self.app.journal_write("user", {"text": text, "via": "agent"})
        out = self.app.run_turn(self.cfg, self.history, text, ctx=ctx)
        self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": out["reply"]}]
        self.app.journal_write("assistant", {"text": out["reply"], "tools": len(out["tools"]), "via": "agent"})
        return out

    def frame(self) -> tuple:
        f = self._agent.grab()
        return f.url.split(",", 1)[1], f.width, f.height

    def windows(self) -> list:
        return [w for w in self._agent.call("List")]

    def act(self, actions: list) -> list:
        import ff_agent

        acts = ff_agent.parse_actions(json.dumps({"actions": actions}))
        frame, done = self._agent.grab(), []
        for a in acts:
            if a["action"] in ff_agent.TERMINAL_STATUS:
                raise ValueError(f"{a['action']} is not something to do on the screen")
            done.append(self._agent.act(frame, a))
        self._agent.settle(self._agent.grab())
        return done

    def open(self, what: str) -> dict:
        tool, key = ("open_url", "url") if "://" in what or what.startswith("www.") else ("open_app", "name")
        return self.app.dispatch_tool(tool, {key: what}, {"index": self.app.app_index(), "cfg": self.cfg})

    def web(self, args: list) -> tuple:
        import ff_chrome

        self.browser()
        env = {**os.environ, "FREEFALL_WEB_PORT": str(ff_chrome.PORT)}
        env.setdefault("FREEFALL_WEB_SESSION", os.environ.get("FREEFALL_SESSION") or f"ff-{os.getpid()}")
        done = subprocess.run([*self.web_cmd, *args], env=env, capture_output=True, text=True, timeout=180, check=False)
        return done.returncode, (done.stdout + done.stderr).strip()

    def browser(self) -> None:
        """The main desktop's Chrome, whichever desktop we work on: it has all the sign-ins, every agent its own tabs."""
        import ff_chrome
        import ff_vdesk

        if _listening(ff_chrome.PORT):
            return
        with open(Path(ff_vdesk.runtime_dir()) / "freefall-seat" / "browser", "a") as lock:  # two agents, one start
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not _listening(ff_chrome.PORT):
                env = ff_vdesk.VirtualDesk(no=0).start(self.app.desk_answers)
                subprocess.Popen(
                    [sys.executable, str(HERE / "ff_chrome.py"), "about:blank"],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            end = time.monotonic() + 60
            while not _listening(ff_chrome.PORT):
                if time.monotonic() > end:
                    raise RuntimeError("FreeFall's Chrome did not start")
                time.sleep(0.1)

    def logins(self) -> dict:
        import ff_chrome
        import ff_vdesk

        if not ff_chrome.may_copy():
            return {
                "ok": False,
                "error": 'copying logins is off (set "copy_logins": true in assistant.json); '
                "ask the owner to sign in inside FreeFall's picture instead",
            }
        if not ff_vdesk.CURRENT and ff_chrome.agents_browsing():
            return {
                "ok": False,
                "error": "other agents have tabs open in that Chrome right now; try again when they are finished",
            }
        if not ff_chrome.quit_chrome(ff_chrome.place(ff_vdesk.CURRENT)[0]):
            return {"ok": False, "error": "FreeFall's Chrome did not close"}
        return ff_chrome.bring_logins(ff_vdesk.CURRENT)


def _listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _obj(props: dict, required: list) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


_S = {"type": "string"}
_N = {"type": "number"}
TOOLS = [
    {
        "name": "freefall_task",
        "description": "Give FreeFall a whole task in plain words; it works the screen of your own Linux desktop (any app, files, a browser) "
        "and returns what happened plus a final screenshot. Say WHAT you want in one or two "
        "sentences, with every detail (names, exact text, where to save), never which buttons to press: it finds the "
        "fastest way itself, and dictated clicks make it slow. It stops and asks before sending, buying, deleting or passwords: the reply is then a "
        "question; answer with another freefall_task only if the owner allowed that. Takes 5-120 s.",
        "inputSchema": _obj({"task": _S}, ["task"]),
    },
    {
        "name": "freefall_see",
        "description": "Screenshot (1280x720) and open windows of your desktop.",
        "inputSchema": _obj({}, []),
    },
    {
        "name": "freefall_act",
        "description": "Drive FreeFall's desktop yourself, 1-6 actions in order, then get a new screenshot. Coordinates are pixels of the "
        "last screenshot. Actions: click/double_click/right_click {x,y,target: what is there}, move {x,y}, type {text}, key {keys:'ctrl+s'}, "
        "scroll {x,y,amount}, drag {x1,y1,x2,y2}, wait {ms}.",
        "inputSchema": _obj(
            {
                "actions": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 6,
                    "items": {
                        "type": "object",
                        "required": ["action"],
                        "properties": {
                            "action": _S,
                            "x": _N,
                            "y": _N,
                            "x1": _N,
                            "y1": _N,
                            "x2": _N,
                            "y2": _N,
                            "amount": _N,
                            "ms": _N,
                            "text": _S,
                            "keys": _S,
                            "target": _S,
                        },
                    },
                }
            },
            ["actions"],
        ),
    },
    {
        "name": "freefall_open",
        "description": "Open an installed app by name, or a web address, on FreeFall's desktop.",
        "inputSchema": _obj({"what": _S}, ["what"]),
    },
    {
        "name": "freefall_web",
        "description": "Work on websites by page element, without a desktop, in the one Chrome the owner signs in to (Google, stores, mail). "
        "All agents use it at once, each in its own tabs; stay out of tabs you did not open. It is signed in as the owner: do not send, buy, post or delete unless the owner asked for it. "
        'args is one command: ["open",URL] | ["snap"] numbered elements | ["click",N] | ["fill",N,TEXT] | '
        '["press",KEY] | ["text"] | ["goto",URL] | ["tabs"] | ["use",ID] | ["eval",JS] | ["help"]; finish with ["done"].',
        "inputSchema": _obj({"args": {"type": "array", "items": _S, "minItems": 1}}, ["args"]),
    },
    {
        "name": "freefall_desk",
        "description": 'Your own desktop comes by itself with the first call, so you rarely need this. use: "done" = finished, close '
        'everything on it and free it for the next agent (always do this at the end); "main" = move to the owner\'s main '
        "FreeFall desktop, only when an app there or the user's Google sign-in on screen is needed (one agent at a time); "
        '"own" = back to one of your own; "status" = who has which desktop.',
        "inputSchema": _obj({"use": {"type": "string", "enum": ["done", "main", "own", "status"]}}, ["use"]),
    },
    {
        "name": "freefall_logins",
        "description": "A site is signed out in FreeFall's Chrome although the owner is signed in on the user's normal Chrome: closes FreeFall's "
        "Chrome and takes over the user's newest sign-ins. If the user is not signed in there either, ask the user to sign in there once.",
        "inputSchema": _obj({}, []),
    },
]


class Server:
    def __init__(self, host, seat: Seat, out, who: str = "an agent", desks=None, main_only: bool = False):
        self.host, self.seat, self.out, self.who = host, seat, out, who
        self.desks, self.main_only = desks, main_only  # desks None: one shared desktop, no leases
        self.lease = None
        self._closed_idle = self._tabs = False  # _tabs: we have tabs open in the shared Chrome
        self._write = threading.Lock()
        self._jobs: queue.Queue = queue.Queue()  # tool calls, one after the other; everything else is answered at once
        self._cancelled: set = set()
        self._running = None  # id of the call that runs now
        self._gone = False

    def send(self, msg: dict) -> None:
        with self._write:
            self.out.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
            self.out.flush()

    def called_off(self) -> bool:
        """The client cancelled this call, or went away."""
        return self._gone or self._running in self._cancelled

    def _work(self) -> None:
        while True:
            try:
                msg = self._jobs.get(timeout=30)
            except queue.Empty:
                self.let_go_if_idle()
                continue
            if msg is None:
                return
            self._running = msg["id"]
            if msg["id"] in self._cancelled:
                continue
            reply = self.answer(msg["method"], msg.get("params") or {})
            if msg["id"] not in self._cancelled:
                self.send({"id": msg["id"], **reply})

    def serve(self, lines) -> None:
        worker = threading.Thread(target=self._work, daemon=True)
        worker.start()
        try:
            self._read(lines)
        finally:
            self._gone = True
            self._jobs.put(None)
            worker.join(60)
            self.finished()

    # ---- whose desktop ------------------------------------------------------------------------------------
    def let_go(self) -> None:
        lease, self.lease = self.lease, None
        if lease:
            lease.close()

    def finished(self) -> None:
        self.let_go()
        if self._tabs:
            self._tabs = False
            with contextlib.suppress(Exception):  # a closed Chrome has no tabs left to close
                self.host.web(["done"])  # only our own

    def let_go_if_idle(self) -> None:
        if self.lease and self.lease.idle():
            self._closed_idle = self.lease.no != 0
            self.let_go()

    def move(self, no: int | None, token=None, doing: str = "") -> None:
        """Take desktop no (None: one of our own) and work there from now on."""
        if self.desks is None or self.lease and (self.lease.no == no or no is None and self.lease.no):
            return
        self.let_go()

        def waiting(holders: str) -> None:
            if token is not None:
                self.send(
                    {
                        "method": "notifications/progress",
                        "params": {
                            "progressToken": token,
                            "progress": 0,
                            "message": f"waiting for a desktop: {holders}"[:200],
                        },
                    }
                )

        lease = self.desks.take(no, f"{self.who}{doing and ': ' + doing}", on_wait=waiting, give_up=self.called_off)
        self.seat = Seat(self.desks.runtime, lease.no)
        self.host.use(lease.no)
        self.lease = lease

    def at_work(self, doing: str, token=None) -> None:
        """Before anything on a desktop: have one, and let everybody see what for."""
        if self.desks is None:
            return
        if self.lease is None:
            self.move(0 if self.main_only else None, token, doing)
        self.lease.label(f"{self.who}{doing and ': ' + doing}")

    def _read(self, lines) -> None:
        for line in lines:
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self.send({"id": None, "error": {"code": -32700, "message": "not JSON"}})
                continue
            if not isinstance(msg, dict) or "method" not in msg:
                continue
            if msg["method"] == "notifications/cancelled":
                self._cancelled.add((msg.get("params") or {}).get("requestId"))
            elif msg["method"] == "tools/call" and "id" in msg:
                self._jobs.put(msg)
            elif "id" in msg:
                self.send({"id": msg["id"], **self.answer(msg["method"], msg.get("params") or {})})

    def answer(self, method: str, params: dict) -> dict:
        if method == "initialize":
            asked = params.get("protocolVersion")
            self.who = str((params.get("clientInfo") or {}).get("name") or self.who)[:40]
            return {
                "result": {
                    "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                    "capabilities": {"tools": {}},
                    "instructions": INSTRUCTIONS,
                    "serverInfo": {"name": "freefall", "version": "1.0.0"},
                }
            }
        if method == "ping":
            return {"result": {}}
        if method == "tools/list":
            return {"result": {"tools": [t for t in TOOLS if self.offered(t["name"])]}}
        if method == "tools/call":
            token = (params.get("_meta") or {}).get("progressToken")
            try:
                ok, content = self.call(str(params.get("name")), params.get("arguments") or {}, token)
                if self._closed_idle and self.lease and self.lease.no:
                    self._closed_idle = False
                    content = [
                        _text(
                            "Note: your earlier desktop was not used for a while and was closed; this is a new, empty desktop."
                        ),
                        *content,
                    ]
            except Exception as exc:  # noqa: BLE001 - the calling agent must read it, the server must live on
                ok, content = False, [_text(f"{type(exc).__name__}: {exc}")]
            finally:
                if self.lease:
                    self.lease.used = time.monotonic()
            return {"result": {"content": content, "isError": not ok}}
        return {"error": {"code": -32601, "message": f"unknown method {method}"}}

    def offered(self, name: str) -> bool:
        if name == "freefall_act":  # planners hand work over; raw control is for people at the command line
            return bool(getattr(self.host, "direct_control", False))
        if name == "freefall_desk":
            return self.desks is not None
        return name != "freefall_web" or bool(self.host.web)

    def _picture(self) -> list:
        data, _w, _h = self.host.frame()
        return [{"type": "image", "data": data, "mimeType": "image/jpeg"}]

    def call(self, name: str, args: dict, token=None) -> tuple:
        if name == "freefall_task":
            text = str(args.get("task") or "").strip()
            if not text:
                raise ValueError("task is empty")

            def progress(step: dict) -> None:
                if token is not None:
                    self.send(
                        {
                            "method": "notifications/progress",
                            "params": {
                                "progressToken": token,
                                "progress": step.get("step", 0),
                                "message": str(step.get("saw") or "")[:200],
                            },
                        }
                    )

            self.at_work(text, token)
            with self.seat.take(f"{self.who}: {text}", give_up=self.called_off):
                self.host.ready()
                inbox = self.seat.inbox()
                out = self.host.task(
                    text, progress, lambda: self.called_off() or self.seat.stopped(), self.seat.held, inbox
                )
                said = [_text(f"The owner said to FreeFall meanwhile: {'; '.join(inbox.heard)}")] if inbox.heard else []
                tools = out.get("tools") or []
                return not tools or bool(tools[-1].get("ok")), [_text(out["reply"]), *said, *self._picture()]
        if name == "freefall_see":
            self.at_work("looking", token)
            self.host.ready()
            return True, [_text(_windows(self.host.windows())), *self._picture()]
        if not self.offered(name):
            raise ValueError(f"no tool named {name}")
        if name == "freefall_desk":
            return self.desk(str(args.get("use") or ""), token)
        if name == "freefall_act":
            self.at_work("clicking and typing", token)
            with self.seat.take(f"{self.who}: clicking and typing"):
                self.host.ready()
                done = self.host.act(list(args.get("actions") or []))
                return True, [_text("; ".join(done) + "\n" + _windows(self.host.windows())), *self._picture()]
        if name == "freefall_open":
            self.at_work(f"opening {args.get('what')}", token)
            with self.seat.take(f"{self.who}: opening {args.get('what')}"):
                self.host.ready()
                out = self.host.open(str(args.get("what") or ""))
                return bool(out.get("ok")), [_text(json.dumps(out))]
        if name == "freefall_web":
            self._tabs = True
            code, text = self.host.web([str(a) for a in args.get("args") or ["help"]])
            return code == 0, [_text(text or "ok")]
        if name == "freefall_logins":
            self.at_work("refreshing sign-ins", token)
            with self.seat.take(f"{self.who}: refreshing sign-ins"):
                out = self.host.logins()
                return bool(out.get("ok")), [_text(json.dumps(out))]
        raise ValueError(f"no tool named {name}")

    def desk(self, use: str, token=None) -> tuple:
        if use == "done":
            self.finished()
            return True, [_text("Your desktop and your browser tabs are closed and free for the next agent.")]
        if use in ("main", "own"):
            self.move(0 if use == "main" else None, token)
        elif use != "status":
            raise ValueError("use is done, main, own or status")
        here = {None: "You have no desktop yet", 0: "You are on the owner's main desktop"}.get(
            self.lease and self.lease.no, f"You have desktop {self.lease and self.lease.no}"
        )
        return True, [_text(f"{here}. {_desks(self.desks)}")]


def _desks(desks) -> str:
    rows = [f"{'main' if not t['no'] else t['no']}: {t['who']}" for t in desks.tenants()]
    return f"In use: {'; '.join(rows) or 'none'}. Agents can have {desks.count} at a time."


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


def _windows(wins: list) -> str:
    return "windows: " + (
        "; ".join(
            f"{'*' if w.get('focus') else ''}{w.get('app_name') or w.get('wm_class')}: {w.get('title')}" for w in wins
        )
        or "none"
    )


def cli(argv: list, host, seat: Seat, out=None, desks=None) -> int:
    out = out or sys.stdout
    cmd, rest = (argv[0], argv[1:]) if argv else ("help", [])
    if cmd == "mcp":
        Server(host, seat, out, desks=desks).serve(sys.stdin)
        return 0
    if cmd == "desks" and desks:
        print(_desks(desks), file=out)
        return 0
    if cmd == "browser":
        host.browser()
        return 0
    picture = None
    if cmd == "do" and rest:
        name, args = "freefall_task", {"task": " ".join(rest)}
    elif cmd == "see":
        name, args, picture = "freefall_see", {}, rest[0] if rest else None
    elif cmd == "act" and rest:
        host.direct_control = True
        name, args = "freefall_act", {"actions": json.loads(rest[0])}
    elif cmd == "open" and rest:
        name, args = "freefall_open", {"what": " ".join(rest)}
    elif cmd == "web":
        name, args = "freefall_web", {"args": rest or ["help"]}
    elif cmd == "logins":
        name, args = "freefall_logins", {}
    else:
        print(__doc__, file=out)
        return 0 if cmd in ("help", "-h", "--help") else 2
    # looking disturbs nobody; everything else waits for an agent that has the main desktop
    server = Server(
        host, seat, out, "the command line", desks=None if name == "freefall_see" else desks, main_only=True
    )
    try:
        reply = server.answer("tools/call", {"name": name, "arguments": args})["result"]
    finally:
        server.let_go()
    for part in reply["content"]:
        if part["type"] == "text":
            print(part["text"], file=out)
        elif picture == "-":
            print(part["data"], file=out)
        elif picture:
            Path(picture).write_bytes(base64.b64decode(part["data"]))
            print(picture, file=out)
    return 1 if reply["isError"] else 0


def main() -> int:
    import ff_vdesk

    stdout = sys.stdout
    sys.stdout = sys.stderr  # in mcp mode a stray print would corrupt the protocol
    run = ff_vdesk.runtime_dir()
    os.environ.setdefault("XDG_RUNTIME_DIR", run)
    os.environ.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={run}/bus")
    import ff_desks

    host = AssistantHost()
    return cli(sys.argv[1:], host, Seat(run), stdout, ff_desks.from_config(host.cfg, run))


if __name__ == "__main__":
    sys.exit(main())
