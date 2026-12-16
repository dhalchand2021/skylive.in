"""Windows Credential Manager storage for provider API keys.

Secrets are stored as generic credentials under ``Freefall/<ENV_NAME>`` for
the current user. Only environment variable names declared in
``config.DEFAULT_KEY_ENVS`` are accepted.
"""
from __future__ import annotations

import ctypes
import sys
from typing import Protocol

__all__ = ["WindowsCredentialError", "delete_key", "get_key", "set_key"]


_DWORD = ctypes.c_uint32
_BOOL = ctypes.c_int32
_LPWSTR = ctypes.c_wchar_p
_LPBYTE = ctypes.POINTER(ctypes.c_ubyte)

_CREDENTIAL_TARGET_PREFIX = "Freefall"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_CREDENTIAL_FLAGS_NONE = 0
_ERROR_NOT_FOUND = 1168


class _FILETIME(ctypes.Structure):
    _fields_ = [
        ("dwLowDateTime", _DWORD),
        ("dwHighDateTime", _DWORD),
    ]


class _CREDENTIAL_ATTRIBUTEW(ctypes.Structure):
    _fields_ = [
        ("Keyword", _LPWSTR),
        ("Flags", _DWORD),
        ("ValueSize", _DWORD),
        ("Value", _LPBYTE),
    ]


class CREDENTIALW(ctypes.Structure):
    """Canonical Win32 CREDENTIALW layout (80 bytes on 64-bit Windows)."""

    _fields_ = [
        ("Flags", _DWORD),
        ("Type", _DWORD),
        ("TargetName", _LPWSTR),
        ("Comment", _LPWSTR),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", _DWORD),
        ("CredentialBlob", _LPBYTE),
        ("Persist", _DWORD),
        ("AttributeCount", _DWORD),
        ("Attributes", ctypes.POINTER(_CREDENTIAL_ATTRIBUTEW)),
        ("TargetAlias", _LPWSTR),
        ("UserName", _LPWSTR),
    ]


class WindowsCredentialError(RuntimeError):
    """Credential failure containing only a category and optional Win32 code."""

    def __init__(
        self,
        category: str,
        winerror: int | None = None,
        detail: str | None = None,
    ) -> None:
        self.category = category
        self.winerror = winerror
        self.detail = detail
        message = category
        if detail:
            message = f"{category}: {detail}"
        if winerror is not None:
            message = f"{message} (Windows error {winerror})"
        super().__init__(message)


class _CredentialApi(Protocol):
    def write(self, credential: CREDENTIALW, flags: int) -> tuple[bool, int]:
        ...

    def read(
        self,
        target_name: str,
        credential_type: int,
        flags: int,
    ) -> tuple[bool, int, ctypes.POINTER(CREDENTIALW) | None]:
        ...

    def delete(
        self,
        target_name: str,
        credential_type: int,
        flags: int,
    ) -> tuple[bool, int]:
        ...

    def free(self, credential: ctypes.POINTER(CREDENTIALW)) -> None:
        ...


class _Win32CredentialApi:
    """Thin ctypes adapter around advapi32 credential functions."""

    def __init__(self) -> None:
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self._advapi32 = advapi32

        self._cred_write = advapi32.CredWriteW
        self._cred_write.argtypes = [ctypes.POINTER(CREDENTIALW), _DWORD]
        self._cred_write.restype = _BOOL

        self._cred_read = advapi32.CredReadW
        self._cred_read.argtypes = [
            _LPWSTR,
            _DWORD,
            _DWORD,
            ctypes.POINTER(ctypes.POINTER(CREDENTIALW)),
        ]
        self._cred_read.restype = _BOOL

        self._cred_delete = advapi32.CredDeleteW
        self._cred_delete.argtypes = [_LPWSTR, _DWORD, _DWORD]
        self._cred_delete.restype = _BOOL

        self._cred_free = advapi32.CredFree
        self._cred_free.argtypes = [ctypes.c_void_p]
        self._cred_free.restype = None

    def write(self, credential: CREDENTIALW, flags: int) -> tuple[bool, int]:
        ctypes.set_last_error(0)
        ok = bool(self._cred_write(ctypes.byref(credential), flags))
        return ok, 0 if ok else int(ctypes.get_last_error())

    def read(
        self,
        target_name: str,
        credential_type: int,
        flags: int,
    ) -> tuple[bool, int, ctypes.POINTER(CREDENTIALW) | None]:
        credential = ctypes.POINTER(CREDENTIALW)()
        ctypes.set_last_error(0)
        ok = bool(
            self._cred_read(
                target_name,
                credential_type,
                flags,
                ctypes.byref(credential),
            )
        )
        if not ok:
            return False, int(ctypes.get_last_error()), None
        return True, 0, credential

    def delete(
        self,
        target_name: str,
        credential_type: int,
        flags: int,
    ) -> tuple[bool, int]:
        ctypes.set_last_error(0)
        ok = bool(self._cred_delete(target_name, credential_type, flags))
        return ok, 0 if ok else int(ctypes.get_last_error())

    def free(self, credential: ctypes.POINTER(CREDENTIALW)) -> None:
        self._cred_free(ctypes.cast(credential, ctypes.c_void_p))


def _allowed_env_names() -> frozenset[str]:
    from .config import DEFAULT_KEY_ENVS

    return frozenset(
        env_name
        for env_names in DEFAULT_KEY_ENVS.values()
        for env_name in env_names
    )


def _target_name(env_name: str) -> str:
    if not isinstance(env_name, str) or env_name not in _allowed_env_names():
        raise WindowsCredentialError(
            "invalid_env_name",
            detail="environment name is not an allowed provider key",
        )
    return f"{_CREDENTIAL_TARGET_PREFIX}/{env_name}"


def _encode_secret(value: str) -> bytes:
    if not isinstance(value, str) or not value.strip():
        raise WindowsCredentialError(
            "invalid_secret",
            detail="secret must be a non-empty string",
        )
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError:
        raise WindowsCredentialError(
            "invalid_secret",
            detail="secret is not valid UTF-8 text",
        ) from None


def _get_win32_api() -> _CredentialApi:
    if sys.platform != "win32":
        raise WindowsCredentialError(
            "unsupported_platform",
            detail="Windows Credential Manager is only available on Windows",
        )
    try:
        return _Win32CredentialApi()
    except (AttributeError, OSError) as exc:
        winerror = getattr(exc, "winerror", None)
        raise WindowsCredentialError(
            "credential_backend_unavailable",
            winerror if isinstance(winerror, int) else None,
        ) from None


def set_key(env_name: str, value: str) -> None:
    """Store ``value`` as a persistent generic credential for ``env_name``."""
    target = _target_name(env_name)
    secret = _encode_secret(value)
    api = _get_win32_api()

    # Keep these buffers alive until CredWriteW returns; CREDENTIALW stores
    # raw pointers to both the UTF-16 target and the UTF-8 credential blob.
    target_buffer = ctypes.create_unicode_buffer(target)
    secret_buffer = (ctypes.c_ubyte * len(secret)).from_buffer_copy(secret)

    credential = CREDENTIALW()
    credential.Flags = _CREDENTIAL_FLAGS_NONE
    credential.Type = _CRED_TYPE_GENERIC
    credential.TargetName = ctypes.cast(target_buffer, _LPWSTR)
    credential.Comment = None
    credential.CredentialBlobSize = len(secret)
    credential.CredentialBlob = ctypes.cast(secret_buffer, _LPBYTE)
    # CRED_PERSIST_LOCAL_MACHINE persists in this user's credential set for
    # all later logon sessions of the same user on this computer.
    credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
    credential.AttributeCount = 0
    credential.Attributes = None
    credential.TargetAlias = None
    credential.UserName = None

    ok, winerror = api.write(credential, _CREDENTIAL_FLAGS_NONE)
    if not ok:
        raise WindowsCredentialError("credential_write_failed", int(winerror))


def get_key(env_name: str) -> str | None:
    """Return the stored UTF-8 secret for ``env_name``, or ``None`` if absent."""
    target = _target_name(env_name)
    api = _get_win32_api()

    ok, winerror, credential_pointer = api.read(
        target,
        _CRED_TYPE_GENERIC,
        _CREDENTIAL_FLAGS_NONE,
    )
    if not ok:
        if int(winerror) == _ERROR_NOT_FOUND:
            return None
        raise WindowsCredentialError("credential_read_failed", int(winerror))
    if not credential_pointer:
        raise WindowsCredentialError("credential_read_failed")

    try:
        credential = credential_pointer.contents
        if int(credential.Type) != _CRED_TYPE_GENERIC:
            raise WindowsCredentialError("invalid_credential_type")

        blob_size = int(credential.CredentialBlobSize)
        if blob_size == 0:
            encoded = b""
        else:
            if not credential.CredentialBlob:
                raise WindowsCredentialError("invalid_credential_blob")
            encoded = ctypes.string_at(credential.CredentialBlob, blob_size)
        try:
            return encoded.decode("utf-8")
        except UnicodeDecodeError:
            raise WindowsCredentialError("invalid_credential_encoding") from None
    finally:
        api.free(credential_pointer)


def delete_key(env_name: str) -> None:
    """Delete the stored credential for ``env_name``; absence is not an error."""
    target = _target_name(env_name)
    api = _get_win32_api()

    ok, winerror = api.delete(
        target,
        _CRED_TYPE_GENERIC,
        _CREDENTIAL_FLAGS_NONE,
    )
    if not ok and int(winerror) != _ERROR_NOT_FOUND:
        raise WindowsCredentialError("credential_delete_failed", int(winerror))
