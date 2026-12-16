"""Small Win32 helpers shared by the Windows-only backends.

ctypes only: no new dependency, and nothing here is imported on other platforms
except for the shared tag constant (which is plain data).
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from pathlib import Path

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


_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_WIN_LOCAL_SYSTEM_SID = 22
_WIN_BUILTIN_ADMINISTRATORS_SID = 26
_TRUSTED_INSTALLER_SID = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_DACL_SECURITY_INFORMATION = 0x00000004
_ACL_SIZE_INFORMATION = 2
_ACCESS_ALLOWED_ACE_TYPE = 0
_INHERIT_ONLY_ACE = 0x08
_SECURITY_MAX_SID_SIZE = 68

# Any permission that lets an untrusted principal alter, replace, delete, or
# change ownership/ACLs of the executable or its parent directory.
_UNSAFE_WRITE_MASK = (
    0x00000002  # FILE_WRITE_DATA / FILE_ADD_FILE
    | 0x00000004  # FILE_APPEND_DATA / FILE_ADD_SUBDIRECTORY
    | 0x00000010  # FILE_WRITE_EA
    | 0x00000040  # FILE_DELETE_CHILD
    | 0x00000100  # FILE_WRITE_ATTRIBUTES
    | 0x00010000  # DELETE
    | 0x00040000  # WRITE_DAC
    | 0x00080000  # WRITE_OWNER
    | 0x10000000  # GENERIC_ALL
    | 0x40000000  # GENERIC_WRITE
)


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _TokenUser(ctypes.Structure):
    _fields_ = [("User", _SidAndAttributes)]


class _AclSizeInformation(ctypes.Structure):
    _fields_ = [
        ("AceCount", wintypes.DWORD),
        ("AclBytesInUse", wintypes.DWORD),
        ("AclBytesFree", wintypes.DWORD),
    ]


class _AceHeader(ctypes.Structure):
    _fields_ = [
        ("AceType", ctypes.c_ubyte),
        ("AceFlags", ctypes.c_ubyte),
        ("AceSize", ctypes.c_ushort),
    ]


class _AccessAllowedAce(ctypes.Structure):
    _fields_ = [
        ("Header", _AceHeader),
        ("Mask", wintypes.DWORD),
        ("SidStart", wintypes.DWORD),
    ]


_TRUSTED_SID_BUFFERS: list[ctypes.Array[ctypes.c_char]] | None = None


def _win32_security_dlls():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.OpenProcessToken.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.GetLengthSid.argtypes = [ctypes.c_void_p]
    advapi32.GetLengthSid.restype = wintypes.DWORD
    advapi32.CopySid.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
    advapi32.CopySid.restype = wintypes.BOOL
    advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    advapi32.EqualSid.restype = wintypes.BOOL
    advapi32.CreateWellKnownSid.argtypes = [
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.CreateWellKnownSid.restype = wintypes.BOOL
    advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
    advapi32.GetAclInformation.restype = wintypes.BOOL
    advapi32.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetAce.restype = wintypes.BOOL
    return kernel32, advapi32


def _copy_sid(advapi32, sid_ptr: ctypes.c_void_p) -> ctypes.Array[ctypes.c_char] | None:
    length = advapi32.GetLengthSid(sid_ptr)
    if not length:
        return None
    buf = ctypes.create_string_buffer(length)
    if not advapi32.CopySid(length, buf, sid_ptr):
        return None
    return buf


def _trusted_sids(kernel32, advapi32) -> list[ctypes.Array[ctypes.c_char]] | None:
    """SIDs trusted to own or modify an executable: current user, Administrators,
    SYSTEM, and TrustedInstaller. Returns None (fail closed) if the current user
    SID cannot be read."""
    global _TRUSTED_SID_BUFFERS
    if _TRUSTED_SID_BUFFERS is not None:
        return _TRUSTED_SID_BUFFERS

    sids: list[ctypes.Array[ctypes.c_char]] = []
    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        return None
    try:
        needed = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(needed))
        if not needed.value:
            return None
        raw = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, _TOKEN_USER, raw, needed.value, ctypes.byref(needed)):
            return None
        user_info = _TokenUser.from_buffer(raw)
        user_sid = _copy_sid(advapi32, user_info.User.Sid)
        if user_sid is None:
            return None
        sids.append(user_sid)
    finally:
        kernel32.CloseHandle(token)

    for well_known in (_WIN_BUILTIN_ADMINISTRATORS_SID, _WIN_LOCAL_SYSTEM_SID):
        size = wintypes.DWORD(_SECURITY_MAX_SID_SIZE)
        buf = ctypes.create_string_buffer(_SECURITY_MAX_SID_SIZE)
        if advapi32.CreateWellKnownSid(well_known, None, buf, ctypes.byref(size)):
            sids.append(buf)

    ti_ptr = ctypes.c_void_p()
    if advapi32.ConvertStringSidToSidW(_TRUSTED_INSTALLER_SID, ctypes.byref(ti_ptr)):
        try:
            copied = _copy_sid(advapi32, ti_ptr)
            if copied is not None:
                sids.append(copied)
        finally:
            kernel32.LocalFree(ti_ptr)

    _TRUSTED_SID_BUFFERS = sids
    return sids


def _sid_is_trusted(advapi32, sid_ptr: ctypes.c_void_p, trusted: list[ctypes.Array[ctypes.c_char]]) -> bool:
    return bool(sid_ptr) and any(advapi32.EqualSid(sid_ptr, t) for t in trusted)


def is_safe_owner(path: Path) -> bool:
    """True when `path` is owned by the current user, Administrators, SYSTEM, or
    TrustedInstaller, and its DACL grants no write/modify/delete/ACL permissions
    to any other principal. Fails closed on any error or NULL DACL."""
    if sys.platform != "win32":
        return False
    kernel32, advapi32 = _win32_security_dlls()
    trusted = _trusted_sids(kernel32, advapi32)
    if not trusted:
        return False

    owner_sid = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    sec_desc = ctypes.c_void_p()
    rc = advapi32.GetNamedSecurityInfoW(
        str(path),
        _SE_FILE_OBJECT,
        _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
        ctypes.byref(owner_sid),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(sec_desc),
    )
    if rc != 0:
        return False
    try:
        if not _sid_is_trusted(advapi32, owner_sid, trusted):
            return False
        # A NULL DACL grants unrestricted access to Everyone: fail closed.
        if not dacl.value:
            return False
        info = _AclSizeInformation()
        if not advapi32.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), _ACL_SIZE_INFORMATION):
            return False
        sid_offset = _AccessAllowedAce.SidStart.offset
        for idx in range(info.AceCount):
            ace_ptr = ctypes.c_void_p()
            if not advapi32.GetAce(dacl, idx, ctypes.byref(ace_ptr)):
                return False
            header = _AceHeader.from_address(ace_ptr.value)
            if header.AceType != _ACCESS_ALLOWED_ACE_TYPE or header.AceFlags & _INHERIT_ONLY_ACE:
                continue
            ace = _AccessAllowedAce.from_address(ace_ptr.value)
            if ace.Mask & _UNSAFE_WRITE_MASK:
                trustee_sid = ctypes.c_void_p(ace_ptr.value + sid_offset)
                if not _sid_is_trusted(advapi32, trustee_sid, trusted):
                    return False
        return True
    finally:
        if sec_desc.value:
            kernel32.LocalFree(sec_desc)
