"""Small Win32 helpers shared by the Windows-only backends.

ctypes only: no new dependency, and nothing here is imported on other platforms
except for the shared tag constant (which is plain data).
"""

from __future__ import annotations

import ctypes
import sys

# Marks our own injected events in dwExtraInfo so the input hook can tell
# agent input from real user input, like Quartz's kCGEventSourceUserData tag.
OUR_TAG = 0x05C7D1FE

_DPI_AWARE = False


def ensure_dpi_aware() -> None:
    """Put the process in per-monitor DPI-aware mode (once).

    Display rects, cursor positions and mouse injection then all share the
    same physical virtual-screen pixel space instead of being virtualized by
    Windows at non-100% scaling.
    """
    global _DPI_AWARE
    if _DPI_AWARE or sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    # Windows 10 1703+ supports per-monitor awareness v2.
    set_context = getattr(user32, "SetProcessDpiAwarenessContext", None)
    if set_context and set_context(ctypes.c_void_p(-4)):
        _DPI_AWARE = True
        return

    # Earlier builds support v1. If the host already set a DPI mode, Windows
    # rejects changes. Verify that the current mode still gives physical pixels.
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
    per_monitor = 2
    if shcore.SetProcessDpiAwareness(per_monitor) != 0:
        current = ctypes.c_int()
        if shcore.GetProcessDpiAwareness(None, ctypes.byref(current)) != 0 or current.value != per_monitor:
            raise RuntimeError("Per-monitor DPI awareness unavailable. Run Freefall in a fresh Python process.")
    _DPI_AWARE = True


# ------------------------------------------------------------------ trusted executables (Windows)
# A CLI Freefall may run must be replaceable only by this user, an
# administrator, SYSTEM or TrustedInstaller: its file and its folder (and the
# file and folder a link points to). Windows has no getuid(), so the check reads
# the owner and the DACL through advapi32 (ctypes only).

_WRITE_BITS = (
    0x00000002  # FILE_WRITE_DATA
    | 0x00000010  # FILE_APPEND_DATA
    | 0x00000100  # FILE_WRITE_ATTRIBUTES
    | 0x00010000  # DELETE
    | 0x00040000  # WRITE_DAC
    | 0x00080000  # WRITE_OWNER
    | 0x40000000  # GENERIC_WRITE
    | 0x10000000  # GENERIC_ALL
)
_MACHINE_SIDS = {
    "S-1-5-18",  # LOCAL SYSTEM
    "S-1-5-19",  # LOCAL SERVICE
    "S-1-5-20",  # NETWORK SERVICE
    "S-1-5-32-544",  # BUILTIN\Administrators
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464",  # TrustedInstaller
}


def _windows_api():
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        ctypes.c_int,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    advapi32.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int]
    advapi32.GetAclInformation.restype = wintypes.BOOL
    advapi32.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetAce.restype = wintypes.BOOL
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    return ctypes, wintypes, advapi32, kernel32


def _sid_string(ctypes, wintypes, advapi32, kernel32, sid: int) -> str | None:
    text = wintypes.LPWSTR()
    if not advapi32.ConvertSidToStringSidW(ctypes.c_void_p(sid), ctypes.byref(text)):
        return None
    try:
        return str(text.value or "").upper()
    finally:
        kernel32.LocalFree(text)


def current_user_sid() -> str | None:
    """This process's user SID ("S-1-5-21-..."), or None."""
    if sys.platform != "win32":
        return None
    try:
        ctypes, wintypes, advapi32, kernel32 = _windows_api()
    except (OSError, AttributeError):
        return None
    TOKEN_QUERY = 0x0008
    TokenUser = 1
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, TokenUser, None, 0, ctypes.byref(size))
        if size.value == 0:
            return None
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, TokenUser, buf, size.value, ctypes.byref(size)):
            return None
        # TOKEN_USER starts with SID_AND_ATTRIBUTES { PSID Sid; ... }.
        sid = ctypes.c_void_p.from_buffer(buf).value
        return _sid_string(ctypes, wintypes, advapi32, kernel32, sid) if sid else None
    finally:
        kernel32.CloseHandle(token)


def _dacl_allows_only_trusted(dacl: int | None, trusted: set[str], owner: str | None = None) -> bool:
    """True when no account outside `trusted` may write to the object itself.
    Entries marked inherit-only change only what a new child gets; a child's
    own DACL shows them once they apply, and each CLI file is checked too.
    OWNER RIGHTS (S-1-3-4) stands for the object's owner, so it is the owner's
    SID that decides; CREATOR OWNER (S-1-3-0) is only ever stored on a folder
    for its future children, and those children are checked themselves."""
    if not dacl:
        return False
    try:
        ctypes, wintypes, advapi32, kernel32 = _windows_api()
    except (OSError, AttributeError):
        return False

    class ACL_SIZE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("AceCount", wintypes.DWORD),
            ("AclBytesInUse", wintypes.DWORD),
            ("AclBytesFree", wintypes.DWORD),
        ]

    info = ACL_SIZE_INFORMATION()
    if not advapi32.GetAclInformation(
        ctypes.c_void_p(dacl),
        ctypes.byref(info),
        ctypes.sizeof(info),
        2,  # AclSizeInformation
    ):
        return False
    for i in range(info.AceCount):
        ace = ctypes.c_void_p()
        if not advapi32.GetAce(ctypes.c_void_p(dacl), i, ctypes.byref(ace)) or not ace.value:
            return False
        ace_type = ctypes.c_uint8.from_address(ace.value).value
        if ace_type not in (0, 5):  # ACCESS_ALLOWED_ACE_TYPE, ACCESS_ALLOWED_OBJECT_ACE_TYPE
            continue
        ace_flags = ctypes.c_uint8.from_address(ace.value + 1).value
        if ace_flags & 0x08:  # INHERIT_ONLY_ACE: not this object
            continue
        mask = ctypes.c_uint32.from_address(ace.value + 4).value
        if not mask & _WRITE_BITS:
            continue
        if ace_type == 0:
            sid = _sid_string(ctypes, wintypes, advapi32, kernel32, ace.value + 8)
        else:
            # ACCESS_ALLOWED_OBJECT_ACE: SidStart follows Flags + optional GUIDs.
            flags = ctypes.c_uint32.from_address(ace.value + 8).value
            offset = 12 + (16 if flags & 1 else 0) + (16 if flags & 2 else 0)
            sid = _sid_string(ctypes, wintypes, advapi32, kernel32, ace.value + offset)
        if sid in ("S-1-3-4", "S-1-3-0"):  # OWNER RIGHTS, CREATOR OWNER
            sid = owner
        if sid is None or sid not in trusted:
            return False
    return True


def safe_owner(path) -> bool:
    """Windows: owned by this user or the machine, and only trusted accounts
    may write to it (its DACL). False when anything cannot be read."""
    if sys.platform != "win32":
        return False
    try:
        ctypes, wintypes, advapi32, kernel32 = _windows_api()
    except (OSError, AttributeError):
        return False
    me = current_user_sid()
    if not me:
        return False
    trusted = {me, *_MACHINE_SIDS}
    owner = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    status = advapi32.GetNamedSecurityInfoW(
        str(path),
        1,  # SE_FILE_OBJECT
        0x00000001 | 0x00000004,  # OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
        ctypes.byref(owner),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(sd),
    )
    if status != 0:
        return False
    try:
        if not owner.value:
            return False
        sid = _sid_string(ctypes, wintypes, advapi32, kernel32, owner.value)
        if sid not in trusted:
            return False
        return _dacl_allows_only_trusted(dacl.value, trusted, sid)
    finally:
        if sd.value:
            kernel32.LocalFree(sd)


def system_paths() -> list[str]:
    """Windows' own folders a trusted CLI may use for its interpreter."""
    import os

    root = os.environ.get("SystemRoot") or "C:\\Windows"
    return [root + "\\System32", root, root + "\\System32\\WindowsPowerShell\\v1.0"]
