"""Windows Credential Manager adapter tests.

Fake API tests verify structure, encoding, persistence, and CredFree behavior.
The real round-trip runs only on Windows and uses a unique synthetic target.
"""
from __future__ import annotations

import ctypes
import os
import sys
import uuid
from types import SimpleNamespace

import pytest

from freefall import config as freefall_config
from freefall import windows_credentials as wc


def _expected_wide_bytes(text: str) -> bytes:
    unit = ctypes.sizeof(ctypes.c_wchar)
    if unit == 2:
        return text.encode("utf-16-le") + b"\x00\x00"
    return text.encode("utf-32-le") + (b"\x00" * unit)


def _read_wide_field_bytes(credential: wc.CREDENTIALW, field_name: str) -> bytes | None:
    field = getattr(wc.CREDENTIALW, field_name)
    address = ctypes.c_void_p.from_address(
        ctypes.addressof(credential) + field.offset
    ).value
    if not address:
        return None
    text = getattr(credential, field_name)
    return ctypes.string_at(address, (len(text) + 1) * ctypes.sizeof(ctypes.c_wchar))


class FakeCredentialApi:
    def __init__(self) -> None:
        self.write_calls: list[dict] = []
        self.read_calls: list[tuple[str, int, int]] = []
        self.delete_calls: list[tuple[str, int, int]] = []
        self.freed: list[int | None] = []
        self.read_pointer_addresses: list[int | None] = []
        self.write_result: tuple[bool, int] = (True, 0)
        self.delete_result: tuple[bool, int] = (True, 0)
        self.read_result: tuple[
            bool, int, ctypes.POINTER(wc.CREDENTIALW) | None
        ] = (False, wc._ERROR_NOT_FOUND, None)
        self._held: list[object] = []

    def write(self, credential: wc.CREDENTIALW, flags: int) -> tuple[bool, int]:
        blob_size = int(credential.CredentialBlobSize)
        blob = (
            ctypes.string_at(credential.CredentialBlob, blob_size)
            if blob_size
            else b""
        )
        self.write_calls.append(
            {
                "flags_field": int(credential.Flags),
                "type": int(credential.Type),
                "target": credential.TargetName,
                "target_bytes": _read_wide_field_bytes(credential, "TargetName"),
                "comment": credential.Comment,
                "last_written": (
                    int(credential.LastWritten.dwLowDateTime),
                    int(credential.LastWritten.dwHighDateTime),
                ),
                "blob_size": blob_size,
                "blob": blob,
                "persist": int(credential.Persist),
                "attribute_count": int(credential.AttributeCount),
                "attributes": bool(credential.Attributes),
                "target_alias": credential.TargetAlias,
                "user_name": credential.UserName,
                "flags": flags,
            }
        )
        return self.write_result

    def prepare_read(
        self,
        *,
        target: str,
        blob: bytes,
        credential_type: int = wc._CRED_TYPE_GENERIC,
    ) -> None:
        credential = wc.CREDENTIALW()
        credential.Flags = wc._CREDENTIAL_FLAGS_NONE
        credential.Type = credential_type
        target_buffer = ctypes.create_unicode_buffer(target)
        blob_buffer = (ctypes.c_ubyte * max(1, len(blob)))()
        if blob:
            ctypes.memmove(blob_buffer, blob, len(blob))
        credential.TargetName = ctypes.cast(target_buffer, wc._LPWSTR)
        credential.CredentialBlobSize = len(blob)
        credential.CredentialBlob = ctypes.cast(blob_buffer, wc._LPBYTE)
        credential.Persist = wc._CRED_PERSIST_LOCAL_MACHINE

        pointer = ctypes.pointer(credential)
        self._held.extend([credential, target_buffer, blob_buffer, pointer])
        self.read_result = (True, 0, pointer)

    def read(
        self,
        target_name: str,
        credential_type: int,
        flags: int,
    ) -> tuple[bool, int, ctypes.POINTER(wc.CREDENTIALW) | None]:
        self.read_calls.append((target_name, credential_type, flags))
        if self.read_result[0] and self.read_result[2]:
            self.read_pointer_addresses.append(
                ctypes.cast(self.read_result[2], ctypes.c_void_p).value
            )
        return self.read_result

    def delete(
        self,
        target_name: str,
        credential_type: int,
        flags: int,
    ) -> tuple[bool, int]:
        self.delete_calls.append((target_name, credential_type, flags))
        return self.delete_result

    def free(self, credential: ctypes.POINTER(wc.CREDENTIALW)) -> None:
        self.freed.append(ctypes.cast(credential, ctypes.c_void_p).value)


@pytest.fixture
def fake_api(monkeypatch: pytest.MonkeyPatch) -> FakeCredentialApi:
    fake = FakeCredentialApi()
    monkeypatch.setattr(wc, "_get_win32_api", lambda: fake)
    return fake


def test_credentialw_matches_canonical_win32_layout() -> None:
    pointer_size = ctypes.sizeof(ctypes.c_void_p)
    if pointer_size == 8:
        expected_offsets = [0, 4, 8, 16, 24, 32, 40, 48, 52, 56, 64, 72]
        expected_size = 80
    else:
        expected_offsets = [0, 4, 8, 12, 16, 24, 28, 32, 36, 40, 44, 48]
        expected_size = 52

    fields = [
        "Flags",
        "Type",
        "TargetName",
        "Comment",
        "LastWritten",
        "CredentialBlobSize",
        "CredentialBlob",
        "Persist",
        "AttributeCount",
        "Attributes",
        "TargetAlias",
        "UserName",
    ]
    assert [getattr(wc.CREDENTIALW, name).offset for name in fields] == expected_offsets
    assert ctypes.sizeof(wc.CREDENTIALW) == expected_size
    assert wc.CREDENTIALW.Flags.size == 4
    assert wc.CREDENTIALW.CredentialBlobSize.size == 4


def test_set_key_writes_generic_persistent_utf8_credential(
    fake_api: FakeCredentialApi,
) -> None:
    secret = "synthetic-秘密-🔑\x00-tail"
    wc.set_key("OPENAI_API_KEY", secret)

    assert len(fake_api.write_calls) == 1
    call = fake_api.write_calls[0]
    target = "Freefall/OPENAI_API_KEY"
    encoded = secret.encode("utf-8")

    assert call["flags_field"] == 0
    assert call["type"] == 1
    assert call["persist"] == 2
    assert call["flags"] == 0
    assert call["target"] == target
    assert call["target_bytes"] == _expected_wide_bytes(target)
    if sys.platform == "win32":
        assert call["target_bytes"] == target.encode("utf-16-le") + b"\x00\x00"
    assert call["blob_size"] == len(encoded)
    assert call["blob"] == encoded
    assert call["comment"] is None
    assert call["target_alias"] is None
    assert call["user_name"] is None
    assert call["attribute_count"] == 0
    assert call["attributes"] is False
    assert call["last_written"] == (0, 0)


def test_get_key_decodes_utf8_blob_and_frees_native_buffer(
    fake_api: FakeCredentialApi,
) -> None:
    secret = "synthetic-秘密-\x00-🔑"
    fake_api.prepare_read(
        target="Freefall/OPENAI_API_KEY",
        blob=secret.encode("utf-8"),
    )

    assert wc.get_key("OPENAI_API_KEY") == secret
    assert fake_api.read_calls == [("Freefall/OPENAI_API_KEY", 1, 0)]
    assert fake_api.freed == fake_api.read_pointer_addresses
    assert len(fake_api.freed) == 1
    assert fake_api.freed[0] is not None


def test_get_key_returns_none_when_not_found(fake_api: FakeCredentialApi) -> None:
    assert wc.get_key("OPENAI_API_KEY") is None
    assert fake_api.read_calls == [("Freefall/OPENAI_API_KEY", 1, 0)]
    assert fake_api.freed == []


def test_get_key_frees_buffer_on_invalid_utf8(fake_api: FakeCredentialApi) -> None:
    fake_api.prepare_read(
        target="Freefall/OPENAI_API_KEY",
        blob=b"\xff\xfe\x80",
    )

    with pytest.raises(wc.WindowsCredentialError) as exc_info:
        wc.get_key("OPENAI_API_KEY")

    assert exc_info.value.category == "invalid_credential_encoding"
    assert fake_api.freed == fake_api.read_pointer_addresses


def test_get_key_frees_buffer_on_unexpected_credential_type(
    fake_api: FakeCredentialApi,
) -> None:
    fake_api.prepare_read(
        target="Freefall/OPENAI_API_KEY",
        blob=b"secret-value",
        credential_type=2,
    )

    with pytest.raises(wc.WindowsCredentialError) as exc_info:
        wc.get_key("OPENAI_API_KEY")

    assert exc_info.value.category == "invalid_credential_type"
    assert fake_api.freed == fake_api.read_pointer_addresses


def test_delete_key_uses_generic_target_and_is_idempotent(
    fake_api: FakeCredentialApi,
) -> None:
    wc.delete_key("OPENAI_API_KEY")
    assert fake_api.delete_calls == [("Freefall/OPENAI_API_KEY", 1, 0)]

    fake_api.delete_result = (False, wc._ERROR_NOT_FOUND)
    wc.delete_key("OPENAI_API_KEY")
    assert len(fake_api.delete_calls) == 2


@pytest.mark.parametrize(
    "env_name",
    [
        "",
        "openai_api_key",
        "UNKNOWN_API_KEY",
        "OPENAI_API_KEY/other",
        "OPENAI_API_KEY\n",
        "Freefall/OPENAI_API_KEY",
        "OPENAI_API_KEY\x00",
        None,
        42,
    ],
)
def test_rejects_unknown_or_injected_env_names(
    fake_api: FakeCredentialApi,
    env_name: object,
) -> None:
    for operation in (
        lambda: wc.get_key(env_name),
        lambda: wc.set_key(env_name, "synthetic-secret-value"),
        lambda: wc.delete_key(env_name),
    ):
        with pytest.raises(wc.WindowsCredentialError) as exc_info:
            operation()
        assert exc_info.value.category == "invalid_env_name"

    assert fake_api.write_calls == []
    assert fake_api.read_calls == []
    assert fake_api.delete_calls == []


@pytest.mark.parametrize("secret", ["", "   ", "\t\n", None, b"synthetic-secret"])
def test_rejects_empty_or_non_string_secrets(
    fake_api: FakeCredentialApi,
    secret: object,
) -> None:
    with pytest.raises(wc.WindowsCredentialError) as exc_info:
        wc.set_key("OPENAI_API_KEY", secret)

    assert exc_info.value.category == "invalid_secret"
    assert fake_api.write_calls == []


def test_win32_error_categories_do_not_expose_secret(
    fake_api: FakeCredentialApi,
) -> None:
    secret = "synthetic-super-secret-value"
    fake_api.write_result = (False, 5)
    with pytest.raises(wc.WindowsCredentialError) as write_exc:
        wc.set_key("OPENAI_API_KEY", secret)
    assert write_exc.value.category == "credential_write_failed"
    assert write_exc.value.winerror == 5
    assert str(write_exc.value) == "credential_write_failed (Windows error 5)"
    assert secret not in str(write_exc.value)

    fake_api.read_result = (False, 1312, None)
    with pytest.raises(wc.WindowsCredentialError) as read_exc:
        wc.get_key("OPENAI_API_KEY")
    assert read_exc.value.category == "credential_read_failed"
    assert read_exc.value.winerror == 1312
    assert str(read_exc.value) == "credential_read_failed (Windows error 1312)"

    fake_api.delete_result = (False, 87)
    with pytest.raises(wc.WindowsCredentialError) as delete_exc:
        wc.delete_key("OPENAI_API_KEY")
    assert delete_exc.value.category == "credential_delete_failed"
    assert delete_exc.value.winerror == 87
    assert str(delete_exc.value) == "credential_delete_failed (Windows error 87)"


def test_non_windows_call_raises_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wc, "sys", SimpleNamespace(platform="linux"))

    with pytest.raises(wc.WindowsCredentialError) as exc_info:
        wc.get_key("OPENAI_API_KEY")

    assert exc_info.value.category == "unsupported_platform"
    assert "Windows" in str(exc_info.value)


def test_all_configured_provider_keys_are_allowed(
    fake_api: FakeCredentialApi,
) -> None:
    env_names = [
        env_name
        for names in freefall_config.DEFAULT_KEY_ENVS.values()
        for env_name in names
    ]
    for env_name in env_names:
        assert wc.get_key(env_name) is None

    assert [target for target, _type, _flags in fake_api.read_calls] == [
        f"Freefall/{env_name}" for env_name in env_names
    ]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Credential Manager only")
def test_real_credential_manager_roundtrip_uses_synthetic_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    synthetic_env = (
        f"FREEFALL_TEST_SYNTHETIC_{os.getpid()}_{uuid.uuid4().hex.upper()}"
    )
    first = "synthetic-roundtrip-秘密-🔑-v1"
    second = "synthetic-roundtrip-秘密-🔑-v2"

    monkeypatch.setitem(
        freefall_config.DEFAULT_KEY_ENVS,
        "synthetic-test-only",
        [synthetic_env],
    )
    try:
        assert wc.get_key(synthetic_env) is None
        try:
            wc.set_key(synthetic_env, first)
        except wc.WindowsCredentialError as exc:
            if exc.category == "credential_write_failed" and exc.winerror == 1312:
                pytest.skip(
                    "current logon session has no persistent Windows credential store "
                    "(Windows error 1312)"
                )
            raise
        assert wc.get_key(synthetic_env) == first

        wc.set_key(synthetic_env, second)
        assert wc.get_key(synthetic_env) == second

        wc.delete_key(synthetic_env)
        assert wc.get_key(synthetic_env) is None
        wc.delete_key(synthetic_env)
    finally:
        wc.delete_key(synthetic_env)
