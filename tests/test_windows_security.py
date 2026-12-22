import ctypes
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

from freefall import windows_security as security


class FakeLocalFree:
    def __init__(self):
        self.argtypes = None
        self.restype = None
        self.freed = []

    def __call__(self, value):
        assert self.argtypes == [wintypes.HLOCAL]
        assert self.restype is wintypes.HLOCAL
        self.freed.append(ctypes.cast(value, wintypes.HLOCAL).value)


def fake_win_dll(monkeypatch, advapi32, kernel32):
    def load(name, use_last_error=False):
        assert use_last_error is True
        return {"advapi32": advapi32, "kernel32": kernel32}[name]

    class PoisonWindll:
        def __getattr__(self, name):
            raise AssertionError(f"unexpected ctypes.windll.{name}")

    monkeypatch.setattr(security.ctypes, "WinDLL", load, raising=False)
    monkeypatch.setattr(security.ctypes, "windll", PoisonWindll(), raising=False)


def test_set_dacl_frees_descriptor_with_configured_local_free(monkeypatch):
    local_free = FakeLocalFree()
    seen = []

    def convert(value, revision, descriptor, size):
        descriptor._obj.value = 0x1234
        size._obj.value = 64
        return True

    def set_security(path, information, descriptor):
        seen.append((path, information, descriptor.value))
        return True

    expected = ("(A;;FA;;;S-1-5-21-1)", "(A;;FA;;;SY)")
    advapi32 = SimpleNamespace(
        ConvertStringSecurityDescriptorToSecurityDescriptorW=convert,
        SetFileSecurityW=set_security,
    )
    fake_win_dll(monkeypatch, advapi32, SimpleNamespace(LocalFree=local_free))
    monkeypatch.setattr(security, "_sddl", lambda path, inherit: ("D:P" + "".join(expected), expected))
    monkeypatch.setattr(security, "_read_dacl", lambda path: expected)

    security._set_dacl(Path("fixture"), inherit=False)

    assert seen == [("fixture", security._DACL_SECURITY_INFORMATION, 0x1234)]
    assert local_free.freed == [0x1234]


def test_read_dacl_frees_string_with_configured_local_free(monkeypatch):
    sddl = "O:SYD:P(A;;FA;;;S-1-5-21-1)(A;;FA;;;S-1-5-18)"
    text = ctypes.create_unicode_buffer(sddl)
    local_free = FakeLocalFree()

    def get_security(path, information, descriptor, size, needed):
        if descriptor is None:
            needed._obj.value = 64
            return False
        assert size.value == 64
        return True

    def convert(descriptor, revision, information, value, length):
        ctypes.memmove(
            ctypes.addressof(value._obj),
            ctypes.byref(ctypes.c_void_p(ctypes.addressof(text))),
            ctypes.sizeof(ctypes.c_void_p),
        )
        length._obj.value = len(sddl)
        return True

    advapi32 = SimpleNamespace(
        GetFileSecurityW=get_security,
        ConvertSecurityDescriptorToStringSecurityDescriptorW=convert,
    )
    fake_win_dll(monkeypatch, advapi32, SimpleNamespace(LocalFree=local_free))

    assert security._read_dacl(Path("fixture")) == (
        "(A;;FA;;;S-1-5-21-1)",
        "(A;;FA;;;SY)",
    )
    assert local_free.freed == [ctypes.addressof(text)]
