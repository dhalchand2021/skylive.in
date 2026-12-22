"""Offline unit tests for Windows UI Automation element lookup (`act/ax_win.py`)."""

from __future__ import annotations

import ctypes

from freefall.act import ax_win


def test_element_chain_returns_empty_off_windows(monkeypatch):
    monkeypatch.setattr(ax_win.sys, "platform", "linux")
    assert ax_win.element_chain(100, 200) == []


def test_element_chain_builds_hierarchy_and_masks_passwords(monkeypatch):
    monkeypatch.setattr(ax_win.sys, "platform", "win32")
    monkeypatch.setattr(ax_win, "ensure_dpi_aware", lambda: None)

    uia_ptr = ctypes.c_void_p(1)
    el_pw = ctypes.c_void_p(2)
    parent_win = ctypes.c_void_p(3)
    walker_ptr = ctypes.c_void_p(4)

    released: list[int] = []
    co_uninit = []

    class FakeOle32:
        def CoInitializeEx(self, *_args):
            return 0

        def CoCreateInstance(self, _clsid, _outer, _ctx, _iid, out_ptr):
            ctypes.cast(out_ptr, ctypes.POINTER(ctypes.c_void_p))[0] = uia_ptr.value
            return 0

        def CoUninitialize(self):
            co_uninit.append(True)

    class FakeWindll:
        ole32 = FakeOle32()

    monkeypatch.setattr(ax_win.ctypes, "windll", FakeWindll(), raising=False)
    monkeypatch.setattr(ax_win, "_bstr_to_str", lambda ptr: "Sign in" if ptr.value == 99 else "")

    def fake_vcall(ptr, slot, _restype, *_argtypes):
        p = ptr.value
        if slot == 2:
            return lambda raw: released.append(raw.value) or 0
        if p == uia_ptr.value and slot == 7:

            def get_el(_u, _pt, out_el):
                ctypes.cast(out_el, ctypes.POINTER(ctypes.c_void_p))[0] = el_pw.value
                return 0

            return get_el
        if p == uia_ptr.value and slot == 14:

            def get_walker(_u, out_w):
                ctypes.cast(out_w, ctypes.POINTER(ctypes.c_void_p))[0] = walker_ptr.value
                return 0

            return get_walker
        if p == walker_ptr.value and slot == 3:

            def get_parent(_w, cur, out_p):
                if cur.value == el_pw.value:
                    ctypes.cast(out_p, ctypes.POINTER(ctypes.c_void_p))[0] = parent_win.value
                    return 0
                return 1

            return get_parent
        if slot == 21:

            def get_ctype(el, out_t):
                ctypes.cast(out_t, ctypes.POINTER(ctypes.c_int))[0] = 50004 if el.value == el_pw.value else 50032
                return 0

            return get_ctype
        if slot == 35:

            def is_pw(el, out_b):
                ctypes.cast(out_b, ctypes.POINTER(ctypes.c_int))[0] = 1 if el.value == el_pw.value else 0
                return 0

            return is_pw
        if slot == 23:

            def get_name(el, out_b):
                ctypes.cast(out_b, ctypes.POINTER(ctypes.c_void_p))[0] = 99
                return 0

            return get_name
        if slot == 43:

            def get_rect(el, out_r):
                r = ctypes.cast(out_r, ctypes.POINTER(ax_win._RECT)).contents
                if el.value == el_pw.value:
                    r.left, r.top, r.right, r.bottom = 10, 20, 210, 50
                else:
                    r.left, r.top, r.right, r.bottom = 0, 0, 800, 600
                return 0

            return get_rect
        return lambda *_args: 1

    monkeypatch.setattr(ax_win, "_vcall", fake_vcall)

    chain = ax_win.element_chain(15, 25)
    assert len(chain) == 2
    assert chain[0].role == "SecureTextField"
    assert chain[0].title == ""
    assert (chain[0].x, chain[0].y, chain[0].w, chain[0].h) == (10.0, 20.0, 200.0, 30.0)
    assert chain[1].role == "Window"
    assert chain[1].title == "Sign in"
    assert set(released) == {1, 2, 3, 4}
    assert co_uninit == [True]
