"""Run the installed Freefall 0.3.0 with real mouse and keyboard input on Windows,
planned by your ChatGPT plan through the Codex CLI you are signed in to.

    FreefallLive.exe (the desktop shortcut) is the same thing as a small bar on
    screen, with a cursor that shows each step and Yes/No buttons.

    freefall-live --app notepad "type a shopping list"
        Works inside one open app. It sees only that app, your mouse stays
        yours. Steps that need a yes are refused here; the bar asks you.

    freefall-live "open Notepad and type hello"
        Works on your whole main screen with your real mouse and keyboard. It
        asks here in the terminal before going live and before risky steps.

    freefall-live --dry-run "..."                   show the steps, touch nothing
    freefall-live doctor                            health check
    freefall-live trust PATH                        show the trust check for a file

Why this exists: Freefall 0.3.0 refuses every Codex CLI on Windows because its
"could someone else have replaced this program?" check only knows Unix file
owners. This adds the Windows version of that check (file owner and access
list). It does not skip it: a Codex that fails is still refused. It also adds
the Windows version of "go back to the app you were in after you answer a
question here", so approved text is not typed into this terminal, and it opens
apps directly. Nothing in Program Files is changed.

It asks what Freefall asks, and before typing into a password box. With
{"ask_once_per_task": true} in settings.json your yes at the start is for the
whole task: ordinary steps, Enter included, run without a question, and for
steps that Freefall finds risky it asks once per task. What Freefall refuses
outright stays refused either way. Esc twice stops it.
"""

from __future__ import annotations

import _thread
import asyncio
import base64
import contextlib
import ctypes
import dataclasses
import io
import itertools
import json
import math
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import traceback
from ctypes import wintypes
from pathlib import Path

if sys.platform != "win32":
    sys.exit("freefall-live is for Windows only")

# Who may own Codex or be able to change it, besides you.
SYSTEM = "S-1-5-18"
ADMINISTRATORS = "S-1-5-32-544"
TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"

# Any of these rights lets the holder alter or replace the file or folder:
# write data / add file, append / add folder, write EA, delete child, write
# attributes, delete, change permissions, take ownership, generic all / write.
WRITE_RIGHTS = 0x2 | 0x4 | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000 | 0x10000000 | 0x40000000

ACE_ALLOWED, ACE_DENIED, ACE_ALLOWED_CALLBACK = 0x0, 0x1, 0x9
ACE_DENY_TYPES = {ACE_DENIED, 0x6, 0xA, 0xC}
INHERIT_ONLY = 0x08

_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_PVOID = ctypes.c_void_p
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.LocalFree.argtypes = [_PVOID]
_k32.LocalFree.restype = _PVOID
_adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_adv.GetTokenInformation.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    _PVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
_adv.ConvertSidToStringSidW.argtypes = [_PVOID, ctypes.POINTER(_PVOID)]
_adv.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD] + [ctypes.POINTER(_PVOID)] * 5
_adv.GetNamedSecurityInfoW.restype = wintypes.DWORD
_adv.GetAce.argtypes = [_PVOID, wintypes.DWORD, ctypes.POINTER(_PVOID)]


class ACL(ctypes.Structure):
    _fields_ = [
        ("AclRevision", ctypes.c_ubyte),
        ("Sbz1", ctypes.c_ubyte),
        ("AclSize", wintypes.WORD),
        ("AceCount", wintypes.WORD),
        ("Sbz2", wintypes.WORD),
    ]


class ACE(ctypes.Structure):
    _fields_ = [
        ("AceType", ctypes.c_ubyte),
        ("AceFlags", ctypes.c_ubyte),
        ("AceSize", wintypes.WORD),
        ("Mask", wintypes.DWORD),
        ("SidStart", wintypes.DWORD),
    ]


def _sid_text(sid) -> str:
    out = _PVOID()
    if not _adv.ConvertSidToStringSidW(sid, ctypes.byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.wstring_at(out.value)
    finally:
        _k32.LocalFree(out)


def current_user_sid() -> str:
    token = wintypes.HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wintypes.DWORD()
        _adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
        buf = ctypes.create_string_buffer(size.value)
        if not _adv.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return _sid_text(_PVOID.from_buffer(buf))  # TOKEN_USER starts with the SID pointer
    finally:
        _k32.CloseHandle(token)


def trust_problem(path: str | Path) -> str | None:
    """Why someone other than you, Windows or an administrator could change
    `path`, or None when nobody else can. Anything unreadable or unknown is a
    problem (fail closed)."""
    owner, dacl, descriptor = _PVOID(), _PVOID(), _PVOID()
    rc = _adv.GetNamedSecurityInfoW(  # SE_FILE_OBJECT, OWNER | DACL
        str(path), 1, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None, ctypes.byref(descriptor)
    )
    if rc:
        return f"its permissions cannot be read (error {rc})"
    try:
        trusted = {current_user_sid(), SYSTEM, ADMINISTRATORS, TRUSTED_INSTALLER}
        if not owner.value or (who := _sid_text(owner)) not in trusted:
            return f"it is owned by {who if owner.value else 'nobody'}"
        if not dacl.value:
            return "it has no access list, so everyone can change it"
        for i in range(ACL.from_address(dacl.value).AceCount):
            entry = _PVOID()
            if not _adv.GetAce(dacl, i, ctypes.byref(entry)):
                return "its access list cannot be read"
            ace = ACE.from_address(entry.value)
            if ace.AceType in ACE_DENY_TYPES or ace.AceFlags & INHERIT_ONLY:
                continue
            if ace.AceType not in (ACE_ALLOWED, ACE_ALLOWED_CALLBACK):
                return f"its access list has an entry of unknown type {ace.AceType}"
            who = _sid_text(_PVOID(entry.value + ACE.SidStart.offset))
            if ace.Mask & WRITE_RIGHTS and who not in trusted:
                return f"{who} can change it"
        return None
    except OSError as exc:
        return f"its permissions cannot be checked ({exc})"
    finally:
        _k32.LocalFree(descriptor)


def npm_codex() -> list[str]:
    """The real codex.exe inside npm's Codex package. npm's codex.cmd only
    starts Node, which starts this file."""
    root = Path(os.environ.get("APPDATA", "")) / "npm/node_modules/@openai/codex"
    return [str(p) for p in sorted(root.glob("**/vendor/*windows-msvc/**/codex.exe"))] if root.is_absolute() else []


def add_windows_support(chatgpt) -> None:
    """Give Freefall's ChatGPT provider the Windows parts it lacks."""
    unix_find = chatgpt.find_codex

    def find_codex(config=None, env=None, home=None):
        source = os.environ if env is None else env
        if (getattr(config, "codex_bin", "") or source.get("FREEFALL_CODEX_BIN") or "").strip():
            return unix_find(config, env, home)  # an explicit path: that one or nothing
        return next((ok for p in npm_codex() if (ok := chatgpt.trusted_executable(p))), None)

    chatgpt.ownership_issue = lambda: None  # ownership can be checked now, by _safe_owner below
    chatgpt._safe_owner = lambda path: trust_problem(path) is None
    chatgpt.find_codex = find_codex
    # What a Windows program needs to start and find its own settings. API keys stay out.
    chatgpt._ENV_KEEP |= {
        "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMDATA",
        "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERNAME",
    }  # fmt: skip
    chatgpt._SYSTEM_PATH = [os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"), "System32")]
    chatgpt.TOOL_SPEC["description"] = chatgpt.TOOL_DESCRIPTION.replace(
        "the user's Mac", "the user's Windows PC"
    ).replace("cmd+t", "ctrl+t")


_u32 = ctypes.WinDLL("user32", use_last_error=True)
_u32.GetForegroundWindow.restype = wintypes.HWND
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32.GetWindowThreadProcessId.restype = wintypes.DWORD
_u32.SetForegroundWindow.argtypes = [wintypes.HWND]
_u32.IsWindow.argtypes = [wintypes.HWND]
_u32.IsIconic.argtypes = [wintypes.HWND]
_u32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]


class WindowsFrontApp:
    """Freefall's FrontApp (act/focus.py) for Windows. Freefall reads the front
    app back after `activate` and refuses to type when it is not the right one."""

    def __init__(self) -> None:
        self._window: dict[int, int] = {}  # process id -> its window that was last in front

    def front_pid(self) -> int | None:
        for _ in range(12):  # for a moment after a click no window is in front
            if hwnd := _u32.GetForegroundWindow():
                break
            time.sleep(0.05)
        pid = wintypes.DWORD()
        if not hwnd or not _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
            return None
        self._window[pid.value] = hwnd
        return pid.value

    def activate(self, pid: int) -> bool:
        hwnd = self._window.get(pid)
        owner = wintypes.DWORD()
        if not hwnd or not _u32.IsWindow(hwnd) or _u32.IsIconic(hwnd):
            return False
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value != pid:
            return False  # the window handle now belongs to another program
        if _u32.SetForegroundWindow(hwnd):
            return True
        # Windows lets only the program in front hand over the front: join its input queue for the call.
        front, me = _u32.GetWindowThreadProcessId(_u32.GetForegroundWindow(), None), _k32.GetCurrentThreadId()
        if not front or not _u32.AttachThreadInput(me, front, True):
            return False
        try:
            return bool(_u32.SetForegroundWindow(hwnd))
        finally:
            _u32.AttachThreadInput(me, front, False)

    def open_app(self, pid: int) -> bool:
        return False

    def bundle_id(self, pid: int) -> str | None:
        return None  # a macOS idea; None keeps Freefall's stricter defaults

    def app_name(self, pid: int) -> str | None:
        return None


CLIENT = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Freefall/bin/freefall-windows.exe"


TIME_LIMIT_S = 600  # for one task; Freefall's own limits are 30 s (client) and 2 min (brain)
LOOKS_LIMIT = 60  # how often one task may look at the screen; Freefall's own limits are 6 and 10


@contextlib.contextmanager
def app_brain(events: bool = False):
    """Freefall's brain for one app, started here so that it can use Codex. It
    and Freefall's own Windows client prove to each other that they belong
    together (owner token), as Freefall's Start menu entry does."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    url = f"ws://127.0.0.1:{port}/v1/session"
    env = {**os.environ, "FREEFALL_OWNER_TOKEN": secrets.token_hex(32)}
    home = Path.home() / ".freefall"
    home.mkdir(exist_ok=True)
    argv = [sys.executable, "-I", "-B", "-X", "utf8", __file__, "_brain", "--port", str(port), "--only-named-hosted"]
    with open(home / "freefall-live-brain.log", "w", encoding="utf-8") as log:
        brain = subprocess.Popen(
            argv + ["--events"] * events, env=env, encoding="utf-8", stderr=log,
            stdin=subprocess.PIPE if events else subprocess.DEVNULL, stdout=subprocess.PIPE if events else log,
        )  # fmt: skip
    try:
        for _ in range(150):
            if brain.poll() is not None:
                raise RuntimeError(f"Freefall's brain stopped at start; see {home / 'freefall-live-brain.log'}")
            with socket.socket() as s:
                s.settimeout(0.2)
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.1)
        yield brain, url, {**env, "FREEFALL_OWNER_BRAIN": url}
    finally:
        brain.terminate()
        brain.wait()
        (home / f"control-{port}.json").unlink(missing_ok=True)  # it cannot clean up after a terminate


def client_argv(url: str, app: str, text: str, dry_run: bool) -> list[str]:
    mode = "dry-run" if dry_run else "background"
    return [
        str(CLIENT),
        "--brain",
        url,
        "--private",
        app,
        "--mode",
        mode,
        "--text",
        text,
        "--seconds",
        str(TIME_LIMIT_S),
    ]


def run_in_app(app: str, text: str, dry_run: bool) -> int:
    """One task inside one app, in the terminal."""
    try:
        with app_brain() as (_, url, env):
            return subprocess.call(client_argv(url, app, text, dry_run), env=env)
    except KeyboardInterrupt:
        return 130
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1


UNKNOWN = "the focused element is unknown"
PASSWORD = "a password box"
LOOKED: dict[int, tuple] = {}  # command: the picture it was planned on, and what is under it
AGREED: set[str] = set()  # with ASK_ONCE: the kinds of question you said yes to in this task


def setting(name: str) -> bool:
    try:
        return json.loads(Path(__file__).with_name("settings.json").read_text("utf-8-sig")).get(name) is True
    except (OSError, ValueError, AttributeError):
        return False


ASK_ONCE = setting("ask_once_per_task")  # off: every question of Freefall's is asked


def kind_of(reason: str) -> str | None:
    """What a question of Freefall's is about. None for the ordinary steps of
    any task (typing, Enter, a box it cannot name): Start was the yes for those."""
    if reason == UNKNOWN or reason.startswith(("multiline text", "the focused element is ")):
        return None
    if reason.startswith(("risk ", "target is ", "sends", "deletes", "no usable risk score")):
        return "risky"  # sending, deleting, paying
    return reason.partition(":")[0]  # a password box, closing a window, Defender, ...


def add_questions() -> None:
    """Also ask before typing into a password box. With ASK_ONCE, ask nothing for
    ordinary steps, and once for each kind of the others: Freefall 0.3.0 asks
    again at every step, and in a task that mentions sending or paying at every
    click. What it refuses outright stays refused either way."""
    from freefall.brain.loop import Brain
    from freefall.safety import gate
    from freefall.server import dispatch

    assess, ask_terminal, finalize = gate.SafetyGate.assess, Brain._ask_terminal, Brain._finalize

    async def look_first(self, cmd, frame=None, *args, **kwargs):
        LOOKED[id(cmd)] = (frame, kwargs.get("under") or "")
        while len(LOOKED) > 64:
            LOOKED.pop(next(iter(LOOKED)))
        return await assess(self, cmd, frame, *args, **kwargs)

    async def _finalize(self, cmd, assessed):
        if assessed.action != "deny" and cmd.verb == "type" and not self.cfg.dry_run and PASSWORD not in AGREED:
            where = CLICKED[-1:]  # in one app the keyboard may be elsewhere, with you
            if (where or not self.cfg.app_client) and await asyncio.to_thread(password_box, *where):
                assessed = dataclasses.replace(assessed, action="confirm", reason=PASSWORD, fast=False)
        return await finalize(self, cmd, assessed)

    async def _ask_terminal(self, confirm, cmd, verdict):
        if agreed(verdict):  # no question, so Freefall need not find its way back to the app either
            return True
        ok = await ask_terminal(self, confirm, cmd, verdict)
        if ok:
            remember(verdict)
        return ok

    gate.SafetyGate.assess, Brain._finalize, Brain._ask_terminal = look_first, _finalize, _ask_terminal
    ask_client = dispatch.WireGate.ask

    async def ask(self, cmd, verdict):  # one app from the terminal; show_in_app has its own for the bar
        return agreed(verdict) or await ask_client(self, cmd, verdict)

    dispatch.WireGate.ask = ask


def agreed(verdict) -> bool:
    kind = kind_of(verdict.reason)
    return ASK_ONCE and (kind is None or kind in AGREED)


def remember(verdict) -> None:
    if ASK_ONCE:
        AGREED.add(kind_of(verdict.reason))


CLICKED: list[tuple] = []  # one app: the last click, while typing still goes there


class _Variant(ctypes.Structure):
    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("_pad", ctypes.c_ushort * 3),
        ("value", ctypes.c_void_p),
        ("_more", ctypes.c_void_p),
    ]


def _com(obj, slot: int, *types):
    """Method number `slot` of a COM object; a failure raises OSError."""
    table = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    call = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[slot])
    return lambda *args: call(obj, *args)


def _is_password(point: tuple[float, float] | None) -> bool:
    """Ask Windows (UI Automation, IsPassword) about the element with the
    keyboard, or about the one at a point."""
    ole = ctypes.oledll.ole32
    with contextlib.suppress(OSError):
        ole.CoInitializeEx(None, 0)
    ids = []
    for text in ("{ff48dba4-60ef-4201-aa87-54103eef594e}", "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"):
        ids.append((ctypes.c_ubyte * 16)())
        ole.CLSIDFromString(ctypes.c_wchar_p(text), ids[-1])
    automation, element, value = ctypes.c_void_p(), ctypes.c_void_p(), _Variant()
    ole.CoCreateInstance(ids[0], None, 1, ids[1], ctypes.byref(automation))
    if point is None:
        _com(automation, 8, ctypes.c_void_p)(ctypes.byref(element))  # GetFocusedElement
    else:
        at = wintypes.POINT(round(point[0]), round(point[1]))
        _com(automation, 7, wintypes.POINT, ctypes.c_void_p)(at, ctypes.byref(element))  # ElementFromPoint
    _com(element, 10, ctypes.c_int, ctypes.c_void_p)(30019, ctypes.byref(value))  # GetCurrentPropertyValue, IsPassword
    return value.vt == 11 and bool((value.value or 0) & 0xFFFF)


def password_box(point: tuple[float, float] | None = None) -> bool:
    """Whether typing goes into a password box, as far as Windows can tell: the
    box with the keyboard, or the one at a point of the screen."""
    answer: queue.SimpleQueue = queue.SimpleQueue()

    def look() -> None:
        try:
            answer.put(_is_password(point))
        except Exception:
            answer.put(False)

    threading.Thread(target=look, daemon=True).start()
    try:
        return answer.get(timeout=1.5)  # an app that hangs never answers
    except queue.Empty:
        return False


# --- Opening apps ---------------------------------------------------------------

APPS: list[tuple[str, str]] = []  # name in the Start menu, app id
_apps_read = threading.Event()
OTHER_NAMES = {
    "settings": "windows.immersivecontrolpanel", "file explorer": "microsoft.windows.explorer",
    "explorer": "microsoft.windows.explorer", "edge": "msedge", "microsoft edge": "msedge", "chrome": "chrome",
}  # fmt: skip


def read_apps() -> None:
    """The apps in the Start menu, by Windows' own list."""
    try:
        out = subprocess.run(
            [
                str(Path(os.environ["SYSTEMROOT"], r"System32\WindowsPowerShell\v1.0\powershell.exe")), "-NoProfile", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress",
            ],
            capture_output=True, timeout=20, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout  # fmt: skip
        found = [(plain_name(a["Name"]), a["AppID"]) for a in json.loads(out.decode("utf-8-sig"))]
        # Never an uninstaller, whatever it is called here.
        APPS[:] = [a for a in found if not re.search(r"(?i)uninstall|remove|إزالة|إلغاء", a[0])]
    except Exception:
        APPS[:] = []
    finally:
        _apps_read.set()


def plain_name(text: str) -> str:
    return "".join(c for c in text if c.isprintable()).strip()


def find_app(wanted: str) -> tuple[str, str] | None:
    """The installed app with this name, in English or in the language of
    Windows. None when there is none, or when it could be several."""
    _apps_read.wait(10)
    want = re.sub(r"\s+(app|application)$", "", plain_name(wanted).casefold())
    if len(want) < 2:
        return None

    def id_name(app_id: str) -> str:  # Microsoft.WindowsCalculator_8we...!App is calculator
        if "!" not in app_id:
            return ""
        return app_id.split("!")[0].split("_")[0].split(".")[-1].casefold().removeprefix("windows")

    exact = [a for a in APPS if a[0].casefold() == want and not a[1].startswith("_crx_")]
    other = OTHER_NAMES.get(want)
    by_id = [
        a
        for a in APPS
        if (other and a[1].casefold().startswith(other)) or id_name(a[1]) == want.removeprefix("windows ")
    ]
    part = [a for a in APPS if len(want) >= 4 and (a[0].casefold().startswith(want) or id_name(a[1]).startswith(want))]
    for found in (exact, by_id, part if len(part) == 1 else []):
        if found:
            return found[0]
    return None


def _windows() -> set[int]:
    """The windows a person can see."""
    found = set()

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        hidden = wintypes.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(hidden), 4)
        if _u32.IsWindowVisible(hwnd) and not hidden.value and _u32.GetWindowTextLengthW(hwnd):
            found.add(hwnd)
        return True

    _u32.EnumWindows(each, 0)
    return found


def _title(hwnd) -> str:
    text = ctypes.create_unicode_buffer(512)
    _u32.GetWindowTextW(wintypes.HWND(hwnd), text, 512)
    return plain_name(text.value).casefold()


def _to_main_screen(hwnd) -> None:
    """Freefall sees only the main screen: bring a window on another one over."""
    _u32.MonitorFromWindow.restype = _u32.MonitorFromPoint.restype = wintypes.HMONITOR
    if _u32.MonitorFromWindow(wintypes.HWND(hwnd), 2) == _u32.MonitorFromPoint(wintypes.POINT(0, 0), 1):
        return
    full = _u32.IsZoomed(wintypes.HWND(hwnd))
    if full:
        _u32.ShowWindow(wintypes.HWND(hwnd), 9)  # SW_RESTORE
    _u32.SetWindowPos(wintypes.HWND(hwnd), None, 80, 60, 0, 0, 0x0015)  # not its size, order or focus
    if full:
        _u32.ShowWindow(wintypes.HWND(hwnd), 3)  # SW_MAXIMIZE


def open_app(app: tuple[str, str]) -> bool:
    """Open an app as a click in the Start menu does, and wait until its window
    is in front on the main screen. False: not in front after 10 seconds."""
    before, was_front, front = _windows(), _u32.GetForegroundWindow(), WindowsFrontApp()
    os.startfile("shell:AppsFolder\\" + app[1])
    began = time.monotonic()
    while (spent := time.monotonic() - began) < 10:
        time.sleep(0.1)
        now = _u32.GetForegroundWindow()
        if now and now in _windows() and (now != was_front or (spent > 1 and app[0].casefold() in _title(now))):
            _to_main_screen(now)
            time.sleep(0.4)  # let it draw
            return True
        new = _windows() - before
        if new and spent > 1:  # open, but Windows left it behind
            pid = wintypes.DWORD()
            _u32.GetWindowThreadProcessId(max(new), ctypes.byref(pid))
            front._window[pid.value] = max(new)
            front.activate(pid.value)
    return False


def add_open() -> None:
    """Freefall 0.3.0 opens apps on Windows by typing in the Start menu, which
    closes as soon as you answer a question. Let `open "Name"` do it."""
    from freefall.act.executor import Executor, ExecResult
    from freefall.brain import prompt
    from freefall.brain.loop import Brain

    old = "- Press win to open Start, ctrl+l"
    text = prompt._PROMPTS["windows"]
    if text.count(old) != 1 or text.count("press KEY[+KEY] ") != 1:
        return  # not the prompt this was written for
    prompt._PROMPTS["windows"] = text.replace(
        old,
        '- To open an app write open "Name" (open "Calculator", open "Notepad"). Never use Start for that.\n- Press ctrl+l',
    ).replace("press KEY[+KEY] ", 'open "Name"               (open an installed app)\npress KEY[+KEY] ')
    threading.Thread(target=read_apps, daemon=True).start()
    execute, refuses_draw, turn = Executor.execute, Brain.refuses_draw, Brain._turn
    late: list[str] = []  # an app opened in this turn that is not in front yet

    async def _turn(self, *args, **kwargs):
        late.clear()
        return await turn(self, *args, **kwargs)

    async def open_or_execute(self, cmd, frame):
        if cmd.verb != "open" or not self.live:
            return await execute(self, cmd, frame)
        res = ExecResult(cmd)
        app = await asyncio.to_thread(find_app, cmd.args["text"])
        if self.killswitch.stopped:
            res.error = "stopped by kill switch"
        elif not app:
            res.error = "no installed app has that name"
        else:
            try:
                if not await asyncio.to_thread(open_app, app):
                    late.append(app[0])
            except OSError as exc:
                res.error = f"Windows could not open {app[0]}: {exc}"
        res.posted_t, res.injected = self.clock.now(), res.error is None
        res.opened_app = app[0] if app else None
        return res

    def refuses_without_app(self, cmd, timing, assessment):
        """An app that is not installed, or not in front yet, is no reason to end
        the task: tell the planner, and skip the rest of its turn, which was
        meant for that app and would land in another one."""
        if late:
            why = f"{late[0]} is opening but its window is not in front yet"
            advice = "Look at the screen again, and wait if it is still starting."
        elif cmd.verb == "open" and not find_app(cmd.args["text"]):
            why = "no installed app has exactly that name"
            advice = "Try another name, or say that the app is not installed."
        else:
            return refuses_draw(self, cmd, timing, assessment)
        if assessment is not None:
            assessment.cancel()
        self._refused_turn = True
        timing.dispatched_t = self.clock.now()
        timing.extra.update(verdict="deny", soft=True)
        self.confirmed.append(f"{cmd.as_written} (refused: {why})")
        self.feedback.append(f"{cmd.as_written} refused: {why}. The rest of that turn was skipped. {advice}")
        self.print(f"  REFUSED {cmd.raw}: {why}")
        self._finish_timing(timing)
        return True

    Executor.execute, Brain.refuses_draw, Brain._turn = open_or_execute, refuses_without_app, _turn


def own_task_list() -> None:
    """Freefall 0.3.0 keeps unfinished whole-screen tasks on disk and shows them
    to the planner in every later run, so a task you stopped could come back.
    Start each run with an empty list, as its app sessions do."""
    from freefall import tasks

    class FreshTasks(tasks.TaskStore):
        def __init__(self, path=":memory:", *args, **kwargs):
            super().__init__(":memory:", *args, **kwargs)

    tasks.TaskStore = FreshTasks


# --- The window (FreefallLive.exe) starts `freefall_live.py --gui` ------------


class Link:
    """One JSON object per line, both ways, with the program at the other end:
    the window, or the --gui process when this is the brain."""

    def __init__(self, out, first_id: int = 1) -> None:
        self._out, self._lock = out, threading.Lock()
        self._ids = itertools.count(first_id)
        self._open: dict[int, queue.SimpleQueue] = {}
        self.stopped = False
        self.failure = ""  # why the latest step did not work
        self.on_stop = lambda: None
        self.pass_on = lambda line: None  # answers to questions that the brain asked

    def write(self, line: str) -> None:
        with self._lock, contextlib.suppress(OSError, ValueError):  # the other end is gone
            self._out.write(line + "\n")
            self._out.flush()

    def send(self, ev: str, **fields) -> None:
        self.write(json.dumps({"ev": ev, **fields}, ensure_ascii=False))

    def failed(self, error: str) -> None:
        self.failure = plain(error)

    def listen(self, lines) -> None:
        for line in lines:
            msg = json.loads(line)
            if msg.get("stop"):
                break
            if waiting := self._open.get(msg.get("answer")):
                waiting.put(msg.get("yes") is True)
            else:
                self.pass_on(line)
        self.stopped = True  # Stop, or the window is gone
        for waiting in list(self._open.values()):
            waiting.put(False)
        self.on_stop()

    def ask(self, what: str, why: str, yes: str, seconds: int = 55) -> bool:
        """Freefall itself gives up after 60 s. No answer is a no."""
        n, answer = next(self._ids), queue.SimpleQueue()
        self.failure = ""
        self._open[n] = answer
        try:
            if self.stopped:
                return False
            self.send("ask", id=n, seconds=seconds, what=what, why=why, yes=yes, no="No")
            return answer.get(timeout=seconds)
        except queue.Empty:
            return False
        finally:
            del self._open[n]
            self.send("unask")


class LogLines(io.TextIOBase):
    """Stands in for the terminal: every printed line goes to the window."""

    def __init__(self, link: Link) -> None:
        self.link, self.part, self.last = link, "", ""

    def write(self, text: str) -> int:
        *lines, self.part = (self.part + text).split("\n")
        for line in filter(str.strip, lines):
            self.last = line.split("] ", 1)[-1].strip()
            self.link.send("log", text=line)
            if "interrupted: waiting for the user" in line:
                self.link.send("status", text="Paused while you use the mouse")
        return len(text)


WORDS = {  # verb: what the step is called, what the cursor says meanwhile
    "click": ("Click", "Clicking"), "double": ("Double-click", "Double-clicking"), "drag": ("Drag", "Dragging"),
    "scroll": ("Scroll", "Scrolling"), "move": ("Point", "Pointing"), "el_press": ("Click", "Clicking"),
    "el_focus": ("Select", "Selecting"), "type": ("Type", "Typing"), "el_type": ("Type", "Typing"),
    "press": ("Press", "Pressing"), "hold": ("Hold", "Holding"), "open": ("Open", "Opening"), "copy": ("Copy", "Copying"),
}  # fmt: skip


def words(cmd, full: bool = False) -> tuple[str, str]:
    """A step in plain words, and the short label for the cursor."""
    from freefall.commands import element_names

    step, label = WORDS[cmd.verb]
    if cmd.args.get("button") == "right":
        step, label = "Right-click", "Right-clicking"
    names = element_names(cmd.args["element"]) if cmd.args.get("element") else []
    where = f'"{names[0][:60]}"' if names else ""
    if cmd.verb in ("type", "el_type"):
        text = cmd.args["text"]
        what = f'"{text if full or len(text) <= 80 else text[:79] + "…"}"' + (f" into {where}" if where else "")
    elif cmd.verb in ("press", "hold", "open"):
        what = cmd.raw.partition(" ")[2].strip('"')
    else:
        what = where
        return f"{step} {what}".strip(), f"{label} {where}".strip()
    return f"{step} {what}", f"{label} {what}"


def spot(cmd) -> tuple[int, int] | None:
    """Where a step lands, in pixels of the picture Freefall looked at."""
    x, y = cmd.args.get("x", cmd.args.get("x1")), cmd.args.get("y", cmd.args.get("y1"))
    return None if x is None or y is None else (x, y)


def question(cmd, verdict) -> tuple[str, str, str]:
    typing, named = cmd.verb in ("type", "el_type"), cmd.args.get("element")
    what, why = words(cmd, full=True)[0], verdict.reason
    if spot(cmd) and not named:  # the cursor waits there while the window asks
        under = LOOKED.get(id(cmd), (None, ""))[1]
        what = f"{what.partition(' ')[0]} {under[:80] or 'where the yellow pointer is'}"
    if why == PASSWORD:
        why = "This goes into a password box."
    elif why == UNKNOWN:
        why = "Freefall can't tell which box has the keyboard."
    elif why.startswith("target is "):
        why = f"It lands on {why.removeprefix('target is ')}."
    elif why.startswith("risk "):
        why = "Your task may send, delete or pay for something."
    elif why.startswith("no usable risk score"):
        why = "Freefall couldn't judge whether this step is safe."
    else:
        why = why[:1].upper() + why[1:] + "."
    return (
        what + "?",
        why + " A yes covers the rest of this task." * ASK_ONCE,
        "Yes, type it" if typing else "Yes, do it",
    )


def plain(error: str) -> str:
    """Why a step failed, in plain words where Freefall's are not."""
    if "background_focus" in error or "need drive mode" in error:
        return "Freefall can't do this inside one app. Choose Whole screen for it."
    return f"It didn't work: {error}"


def ending(r, failure: str = "") -> dict:
    """Freefall's result in plain words. `failure`: why the last step did not work."""
    text = (r.summary or "").strip()
    if r.status == "done":
        return dict(ok=True, text=text or "Done.")
    start = {
        "asked": "Freefall has a question:",
        "unverified": "Finished, but Freefall couldn't confirm that it worked.",
        "max_turns": "Stopped: this took too many steps.",
        "timeout": "Stopped: this took too long.",
        "stopped": "Stopped.",
        "stuck": "Stopped: Freefall kept repeating the same step.",
    }.get(r.status, "Something went wrong.")
    text = r.error or text
    if text == "command failed or denied":  # what Freefall says for both
        start, text = ("Stopped.", failure) if failure else ("Stopped: you said no to a step.", "")
    return dict(ok=False, text=f"{start} {text}".strip())


def report_to(link: Link, ended) -> None:
    """Tell the window when Freefall is thinking and how the task ended."""
    from freefall.brain.loop import Brain

    turn, run = Brain._turn, Brain.run

    async def _turn(self, n):
        link.send("status", text="")
        link.send("think")
        return await turn(self, n)

    async def _run(self, task):
        result = await run(self, task)
        ended(ending(result, link.failure))
        return result

    Brain._turn, Brain.run = _turn, _run


def flight_ms(start: tuple[float, float], end: tuple[float, float]) -> int:
    """How long the cursor flies: the Mac app's timing at its "fast" speed."""
    return round(1000 * min(max(math.dist(start, end) / 900, 0.55), 1.2) / 1.6)


def show_whole_screen(link: Link) -> None:
    """Announce each step and move the real mouse there visibly, not in a jump."""
    from freefall.act.events import OSEvent
    from freefall.act.executor import Executor, ExecResult
    from freefall.act.mapping import Mapping
    from freefall.brain.loop import Brain
    from freefall.capture.displays import cursor_position
    from freefall import safety

    execute, interrupt, stop_on_refused = Executor.execute, Brain.interrupt, Brain._stop_on_refused
    moved = [-math.inf]  # when you last moved the mouse
    taken = "interrupted by user input"

    def still() -> bool:
        return time.monotonic() - moved[0] > 0.8

    async def your_turn(self) -> None:
        """You are moving the mouse: wait until you let go of it, then go on
        with the same step. Clicks and keys of yours are a takeover instead."""
        if not self.live or still():
            return
        link.send("status", text="Paused while you use the mouse")
        while not still() and not self.killswitch.stopped:
            await asyncio.sleep(0.05)
        link.send("status", text="")

    async def glide(self, x: float, y: float) -> None:
        t = 0.0
        while t < 1:
            await your_turn(self)
            x0, y0 = cursor_position()
            ms, t0 = flight_ms((x0, y0), (x, y)), time.perf_counter()
            link.send("point", x=x, y=y, label=glide.label, follow=self.live, ms=ms)
            t = await fly(self, x0, y0, x, y, ms, t0)

    async def fly(self, x0, y0, x, y, ms, t0) -> float:
        """Move there. Less than 1: you moved the mouse on the way."""
        while (t := (time.perf_counter() - t0) * 1000 / ms) < 1:
            if self.killswitch.stopped:
                return 1  # execute() reports it
            if self.live and not still():
                return 0
            if self.live:
                k = 4 * t**3 if t < 0.5 else 1 - (2 - 2 * t) ** 3 / 2  # slow, fast, slow
                self.backend.post(OSEvent("mouse_move", x=x0 + (x - x0) * k, y=y0 + (y - y0) * k))
            await asyncio.sleep(0.01)
        return 1

    async def show_and_execute(self, cmd, frame):
        if cmd.verb not in WORDS:
            return await execute(self, cmd, frame)
        count = self.user_event_count or (lambda: 0)
        before = count()
        await your_turn(self)
        step, glide.label = words(cmd)
        link.send("step", text=step)
        if frame is not None and spot(cmd) and self.held.button is None:
            await glide(self, *Mapping.for_frame(frame).to_global(*spot(cmd)))
        else:
            link.send("say", text=glide.label)
        if self.live and count() != before:  # you clicked or typed: the screen may be another one now
            res = ExecResult(cmd, error=taken)
        else:
            res = await execute(self, cmd, frame)
        link.failure = ""
        if res.error and not res.error.endswith(taken):
            link.failed(res.error)
        return res

    def pause_not_stop(self, cmd, why):
        if not why.endswith(taken):  # a takeover pauses the task: Freefall waits for you, then plans again
            stop_on_refused(self, cmd, why)

    async def ask(cmd, verdict) -> bool:
        frame = LOOKED.get(id(cmd), (None,))[0]
        if frame is not None and spot(cmd):
            x, y = Mapping.for_frame(frame).to_global(*spot(cmd))
            link.send("point", x=x, y=y, label="Waiting for you", follow=False, ms=flight_ms(cursor_position(), (x, y)))
        return await asyncio.to_thread(link.ask, *question(cmd, verdict))

    def not_while_answering(self, reason="user input", keycode=None, at=None):
        # Freefall lets you type an answer in a terminal without taking that as
        # "the user took over". The window is answered with the mouse. Esc
        # twice still stops everything: it does not come through here.
        t = time.monotonic() if at is None else at
        if reason == "user mouse_move" and self.executor.held.button is None:
            moved[0] = t  # only a move: no plan is lost, the next step waits for you
            return
        if reason.startswith("user") and t >= self._asked_t and (self._answering or t < self._answered_t):
            return
        interrupt(self, reason, keycode, at)

    Executor.execute, Brain.interrupt, safety.terminal_confirm = show_and_execute, not_while_answering, ask
    Brain._stop_on_refused = pause_not_stop


def show_in_app(link: Link) -> None:
    """In the brain of a one-app run: announce each step, and let the window ask."""
    from freefall.capture.displays import cursor_position
    from freefall.server import dispatch

    execute, was = dispatch.WireSink.execute, []  # was: where the drawn cursor is

    def fly(session, cmd, frame, label: str) -> float:
        """Send the cursor to where a step lands; how long that takes, in seconds."""
        at = dispatch.target(cmd, frame) if frame is not None else None
        xy = on_screen(frame, at["x"], at["y"], session.displays) if at else None
        if not xy:
            return 0
        start = was[-1] if was else cursor_position()
        ms = 1 if start == xy else flight_ms(start, xy)
        was[:] = [xy]
        link.send("point", x=xy[0], y=xy[1], label=label, follow=False, ms=ms)
        return ms / 1000 + 0.05

    async def show_and_execute(self, cmd, frame):
        if cmd.verb not in WORDS:
            return await execute(self, cmd, frame)
        step, label = words(cmd)
        link.send("step", text=step)
        if wait := fly(self.s, cmd, frame, label):
            await asyncio.sleep(wait)
        else:
            link.send("say", text=label)
        res = await execute(self, cmd, frame)
        link.failure = ""
        if res.error:
            link.failed(res.error)
        elif cmd.verb in ("click", "double"):
            CLICKED[:] = was[-1:]
        elif cmd.verb != "type" or set("\t\r\n") & set(cmd.args["text"]):
            CLICKED.clear()
        return res

    async def ask(self, cmd, verdict) -> bool:
        if agreed(verdict):
            return True
        await self.s.label("Waiting for you")
        fly(self.s, cmd, LOOKED.get(id(cmd), (None,))[0], "Waiting for you")
        ok = await asyncio.to_thread(link.ask, *question(cmd, verdict))
        await self.s.label("Working")
        if ok:
            remember(verdict)
        return ok

    dispatch.WireSink.execute, dispatch.WireGate.ask = show_and_execute, ask


def on_screen(frame, x: float, y: float, displays: dict) -> tuple[float, float] | None:
    """A pixel of the picture as a point on the desktop (the reverse of
    freefall.instant.pointer_in_frame)."""
    region = frame.meta.get("region")
    if not region:
        d = displays.get(frame.meta.get("display"))
        if not d:
            return None
        region = [*d["origin"], d["width_pt"], d["height_pt"]]
    left, top, width, height = region
    return left + (x + 0.5) * width / frame.width, top + (y + 0.5) * height / frame.height


def gui_whole_screen(link: Link, task: str) -> dict:
    from freefall import cli

    endings: list[dict] = []
    report_to(link, endings.append)
    show_whole_screen(link)
    link.on_stop = _thread.interrupt_main  # as Ctrl+C: Freefall lets go of held keys
    # The window says what live means before Start, so the "type live" question is not asked again.
    cli.main(["run", "--live", "--yes-live", "--text", task])
    return endings[-1] if endings else dict(ok=False, text=sys.stdout.last or "Freefall ended without saying why.")


def gui_in_app(link: Link, app: str, name: str, task: str) -> dict:
    endings: list[dict] = []

    def from_brain(brain) -> None:
        for line in brain.stdout:
            msg = json.loads(line)
            endings.append(msg) if msg["ev"] == "end" else link.write(line.rstrip("\n"))

    def to_brain(line: str) -> None:
        with contextlib.suppress(OSError, ValueError):
            brain.stdin.write(line.rstrip("\n") + "\n")
            brain.stdin.flush()

    with app_brain(events=True) as (brain, url, env):
        threading.Thread(target=from_brain, args=(brain,), daemon=True).start()
        link.pass_on = to_brain
        said: list[str] = []
        for agreed in (False, True):
            if link.stopped:
                break
            client = subprocess.Popen(
                client_argv(url, app, task, False) + ["--yes"] * agreed,
                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
            )  # fmt: skip
            link.on_stop = client.terminate
            if link.stopped:
                client.terminate()
            said = []
            for line in client.stdout:
                print(line, end="")
                said.append(line.strip())
            client.wait()
            if agreed or link.stopped or not any("needs your yes" in line for line in said):
                break
            to = next(
                (line.rpartition("to: ")[2] for line in said if "hosted services the brain sends" in line), "OpenAI"
            )
            to = to.replace(" (planner)", "")
            why = "It sends pictures and text from this app while it works. Freefall remembers a yes."
            if not link.ask(f"Let Freefall see {name} and send it to {to}?", why, "Yes, allow"):
                return dict(ok=False, text="Nothing was sent. Freefall needs your yes to see an app.")
        time.sleep(0.2)  # the brain's last lines
        if endings:
            return dict(ok=endings[-1]["ok"], text=endings[-1]["text"])
        return dict(
            ok=False, text=next((line for line in reversed(said) if line), "Freefall ended without saying why.")
        )


def gui() -> int:
    link, lines = Link(sys.stdout), iter(sys.stdin.readline, "")
    first = json.loads(next(lines))
    sys.stdout = LogLines(link)
    threading.Thread(target=link.listen, args=(lines,), daemon=True).start()
    try:
        if first.get("app"):
            end = gui_in_app(link, first["app"], first.get("name") or first["app"], first["task"])
        else:
            end = gui_whole_screen(link, first["task"])
    except KeyboardInterrupt:
        end = {}
    except Exception as exc:
        link.send("log", text=traceback.format_exc())
        end = dict(ok=False, text=f"Something went wrong: {exc}")
    link.send("end", **(dict(ok=False, text="Stopped.") if link.stopped or not end else end))
    os._exit(0)  # the reader thread still waits for the window


NOISE = {"thank you", "thanks for watching", "thank you for watching", "you", "bye"}  # what Whisper makes of a noise


def hear() -> int:
    """For the bar's microphone: a spoken sentence per line (16 kHz, 16 bit, one
    channel, base64) in, what Whisper heard out. All on this PC."""
    sys.path.insert(0, str(Path(__file__).with_name("voice-lib")))  # onnx-asr, onnxruntime, numpy
    from freefall.audio import local_speech

    local_speech.THREADS = max(1, (os.cpu_count() or 2) // 2)
    for sound in itertools.chain([""], sys.stdin):  # load it first, while you speak
        try:
            text = local_speech._run("whisper:turbo", base64.b64decode(sound) if sound else None)
            if (text or "").strip(" .!").lower() in NOISE:
                text = ""
        except Exception as exc:
            text, problem = None, str(exc)
        if sound:
            print(json.dumps({"text": text} if text is not None else {"problem": problem}), flush=True)
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "/?"):
        print(__doc__)
        return 0
    if argv[0] == "trust":
        for p in argv[1:] or npm_codex():
            for part in (Path(p), Path(p).parent):
                print(f"{part}: {trust_problem(part) or 'trusted'}")
        return 0

    from freefall import __version__, cli
    from freefall.act import focus
    from freefall.providers import chatgpt

    if __version__ != "0.3.0":
        print(
            f"freefall-live was written for Freefall 0.3.0 and this is {__version__}. "
            "Check whether the new version supports the ChatGPT plan on Windows by itself.",
            file=sys.stderr,
        )
        return 2
    if argv[0] == "_hear":  # started by the bar
        return hear()
    add_windows_support(chatgpt)
    focus.make_front_app = WindowsFrontApp
    # Defaults; your own FREEFALL_ settings win. The safety check stays on this PC.
    os.environ.setdefault("FREEFALL_PROVIDER", "chatgpt:")
    os.environ.setdefault("FREEFALL_DECIDER", "local")
    os.environ.setdefault("FREEFALL_MAX_SECONDS", str(TIME_LIMIT_S))
    os.environ.setdefault("FREEFALL_MAX_TURNS", str(LOOKS_LIMIT))
    os.environ.setdefault("FREEFALL_RUNS_DIR", str(Path.home() / ".freefall" / "runs"))
    if argv[0] == "doctor":
        return cli.main(argv)
    if argv[0] == "_brain":  # started by app_brain
        add_questions()
        if "--events" in argv:  # for the window
            link, sys.stdout = Link(sys.stdout, first_id=1000), sys.stderr
            show_in_app(link)
            report_to(link, lambda end: link.send("end", **end))
            threading.Thread(target=link.listen, args=(iter(sys.stdin.readline, ""),), daemon=True).start()
            argv.remove("--events")
        return cli.main(["serve", *argv[1:]])
    add_questions()
    add_open()
    own_task_list()
    if argv[0] == "--gui":
        # The window names OpenAI as the receiver and says what it does before Start.
        os.environ.update(FREEFALL_PROVIDER="chatgpt:", FREEFALL_DECIDER="local")
        return gui()

    app = None
    if "--app" in argv:
        i = argv.index("--app")
        if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
            print('--app needs an app name, for example: freefall-live --app notepad "type hello"', file=sys.stderr)
            return 2
        app = argv[i + 1]
        argv = argv[:i] + argv[i + 2 :]
    flags = [a for a in argv if a in ("--dry-run", "--yes-live", "--quiet")]
    unknown = [a for a in argv if a.startswith("--") and a not in flags]
    if unknown:
        print(f"unknown option {unknown[0]}; see freefall-live --help", file=sys.stderr)
        return 2
    text = " ".join(a for a in argv if a not in flags).strip()
    if not text:
        print("say what Freefall should do; see freefall-live --help", file=sys.stderr)
        return 2
    if app is not None:
        return run_in_app(app, text, "--dry-run" in flags)
    if "--dry-run" not in flags:
        flags.append("--live")
    return cli.main(["run", *flags, "--text", text])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
