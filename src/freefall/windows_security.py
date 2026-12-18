"""Small Win32 helpers for protecting per-user Freefall data.

The Windows control endpoint contains a bearer token.  Directory inheritance
is normally safe under ``%LOCALAPPDATA%``, but ``FREEFALL_DATA_DIR`` is an
explicit override and can point at a shared location.  Keep the endpoint
usable with custom data paths while replacing the directory DACL with one
that grants access only to the current user and LocalSystem.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re


_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_ERROR_INSUFFICIENT_BUFFER = 122
_DACL_SECURITY_INFORMATION = 0x00000004
_SDDL_REVISION_1 = 1


def _win32() -> bool:
    # Tests patch sys.platform to exercise Windows path selection on POSIX.
    # Native ACL calls must still only run where the Win32 DLLs exist.
    return os.name == "nt"


def _last_error(message: str) -> PermissionError:
    code = ctypes.get_last_error() or 1
    return PermissionError(f"{message} (Windows error {code})")


def _free_local(kernel32, value) -> None:
    free = kernel32.LocalFree
    free.argtypes = [wintypes.HLOCAL]
    free.restype = wintypes.HLOCAL
    free(value)


def _current_user_sid() -> str:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    process = kernel32.GetCurrentProcess
    process.restype = wintypes.HANDLE
    open_token = advapi32.OpenProcessToken
    open_token.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    open_token.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not open_token(process(), _TOKEN_QUERY, ctypes.byref(token)):
        raise _last_error("could not open the current Windows token")
    try:
        get_info = advapi32.GetTokenInformation
        get_info.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID,
                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        get_info.restype = wintypes.BOOL
        needed = wintypes.DWORD()
        get_info(token, _TOKEN_USER, None, 0, ctypes.byref(needed))
        if not needed.value:
            raise _last_error("could not inspect the current Windows token")
        buffer = ctypes.create_string_buffer(needed.value)
        if not get_info(token, _TOKEN_USER, buffer, needed, ctypes.byref(needed)):
            raise _last_error("could not inspect the current Windows token")
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
        to_string = advapi32.ConvertSidToStringSidW
        to_string.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
        to_string.restype = wintypes.BOOL
        value = wintypes.LPWSTR()
        if not to_string(sid, ctypes.byref(value)):
            raise _last_error("could not identify the current Windows user")
        try:
            return value.value
        finally:
            _free_local(kernel32, value)
    finally:
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(token)


def _sddl(path: Path, *, inherit: bool) -> tuple[str, tuple[str, ...]]:
    sid = _current_user_sid()
    flags = "OICI" if inherit else ""
    expected = (
        f"(A;{flags};FA;;;{sid})",
        f"(A;{flags};FA;;;SY)",
    )
    return f"D:P{''.join(expected)}", expected


def _set_dacl(path: Path, *, inherit: bool) -> None:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    descriptor = ctypes.c_void_p()
    size = wintypes.DWORD()
    value, expected = _sddl(path, inherit=inherit)
    convert = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
                        ctypes.POINTER(wintypes.DWORD)]
    convert.restype = wintypes.BOOL
    if not convert(value, _SDDL_REVISION_1, ctypes.byref(descriptor), ctypes.byref(size)):
        raise _last_error("could not create the Windows private ACL")
    try:
        set_security = advapi32.SetFileSecurityW
        set_security.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        set_security.restype = wintypes.BOOL
        if not set_security(str(path), _DACL_SECURITY_INFORMATION, descriptor):
            raise _last_error("could not protect the Freefall control path")
        actual = _read_dacl(path)
        if set(actual) != set(expected):
            raise PermissionError("Freefall control path does not have an owner-only Windows ACL")
    finally:
        _free_local(kernel32, descriptor)


def _read_dacl(path: Path) -> tuple[str, ...]:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_security = advapi32.GetFileSecurityW
    get_security.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.LPVOID,
                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    get_security.restype = wintypes.BOOL
    needed = wintypes.DWORD()
    get_security(str(path), _DACL_SECURITY_INFORMATION, None, 0, ctypes.byref(needed))
    if not needed.value:
        raise _last_error("could not read the Freefall control ACL")
    descriptor = ctypes.create_string_buffer(needed.value)
    if not get_security(str(path), _DACL_SECURITY_INFORMATION, descriptor, needed, ctypes.byref(needed)):
        raise _last_error("could not read the Freefall control ACL")
    to_string = advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW
    to_string.argtypes = [wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                          ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(wintypes.DWORD)]
    to_string.restype = wintypes.BOOL
    value = wintypes.LPWSTR()
    length = wintypes.DWORD()
    if not to_string(descriptor, _SDDL_REVISION_1, _DACL_SECURITY_INFORMATION,
                     ctypes.byref(value), ctypes.byref(length)):
        raise _last_error("could not inspect the Freefall control ACL")
    try:
        dacl = value.value.split("D:", 1)[-1]
        if "S:" in dacl:
            dacl = dacl.split("S:", 1)[0]
        return tuple(re.findall(r"\([^)]*\)", dacl.replace("S-1-5-18", "SY")))
    finally:
        _free_local(kernel32, value)


def ensure_private_directory(path: Path) -> None:
    """Create and verify a per-user directory used by the Windows control API."""
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    if not _win32():
        return
    if not path.is_dir():
        raise NotADirectoryError(path)
    _set_dacl(path, inherit=True)


def ensure_private_file(path: Path) -> None:
    """Apply the same ACL to a newly created endpoint file before publishing it."""
    path = Path(path)
    if not _win32():
        return
    if not path.is_file():
        raise FileNotFoundError(path)
    _set_dacl(path, inherit=False)
