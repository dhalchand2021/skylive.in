"""Windows UI Automation (IUIAutomation) helper for `ax_chain` in `freefall run`.

Provides `element_chain(gx, gy, depth=4)` returning `AXElement` objects compatible
with `act/ax.py`, using pure ctypes COM vtable calls to `UIAutomationCore.dll`
(no extra dependencies). Password fields (`CurrentIsPassword`) never expose text.
"""

from __future__ import annotations

import ctypes
import sys
import uuid
from ctypes import wintypes

from .._win32 import ensure_dpi_aware
from .ax import AXElement

_CLSID_CUIAutomation = uuid.UUID("{FF48DBA4-60EF-4201-AA87-54103EEF594E}").bytes_le
_IID_IUIAutomation = uuid.UUID("{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}").bytes_le

_COINIT_APARTMENTTHREADED = 0x2
_CLSCTX_INPROC_SERVER = 0x1

_CONTROL_TYPES = {
    50000: "Button",
    50001: "Calendar",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "TextField",
    50005: "Link",
    50006: "Image",
    50007: "ListItem",
    50008: "List",
    50009: "Menu",
    50010: "MenuBar",
    50011: "MenuItem",
    50012: "ProgressBar",
    50013: "RadioButton",
    50014: "ScrollBar",
    50015: "Slider",
    50016: "Spinner",
    50017: "StatusBar",
    50018: "Tab",
    50019: "TabItem",
    50020: "StaticText",
    50021: "ToolBar",
    50022: "ToolTip",
    50023: "Tree",
    50024: "TreeItem",
    50025: "Custom",
    50026: "Group",
    50027: "Thumb",
    50028: "DataGrid",
    50029: "DataItem",
    50030: "Document",
    50031: "SplitButton",
    50032: "Window",
    50033: "Pane",
    50034: "Header",
    50035: "HeaderItem",
    50036: "Table",
    50037: "TitleBar",
    50038: "Separator",
}


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


def _vcall(ptr: ctypes.c_void_p, slot: int, restype, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return fn_type(vtbl[slot])


def _release(ptr: ctypes.c_void_p) -> None:
    if ptr and ptr.value:
        try:
            _vcall(ptr, 2, wintypes.ULONG)(ptr)
        except Exception:
            pass


def _bstr_to_str(bstr_ptr: ctypes.c_void_p) -> str:
    if not bstr_ptr or not bstr_ptr.value:
        return ""
    try:
        return ctypes.wstring_at(bstr_ptr.value)
    finally:
        ctypes.windll.oleaut32.SysFreeString(bstr_ptr)


def _describe_element(el: ctypes.c_void_p) -> AXElement:
    role = "element"
    title = ""
    x = y = w = h = 0.0

    ctype = ctypes.c_int(0)
    if _vcall(el, 21, ctypes.HRESULT, ctypes.POINTER(ctypes.c_int))(el, ctypes.byref(ctype)) == 0:
        role = _CONTROL_TYPES.get(ctype.value, role)

    if role == "element":
        loc = ctypes.c_void_p()
        if _vcall(el, 22, ctypes.HRESULT, ctypes.POINTER(ctypes.c_void_p))(el, ctypes.byref(loc)) == 0:
            s = _bstr_to_str(loc)
            if s:
                role = s

    is_pw = wintypes.BOOL(0)
    if _vcall(el, 35, ctypes.HRESULT, ctypes.POINTER(wintypes.BOOL))(el, ctypes.byref(is_pw)) == 0 and is_pw.value:
        role = "SecureTextField"
    else:
        bname = ctypes.c_void_p()
        if _vcall(el, 23, ctypes.HRESULT, ctypes.POINTER(ctypes.c_void_p))(el, ctypes.byref(bname)) == 0:
            title = _bstr_to_str(bname)

    rect = _RECT()
    if _vcall(el, 43, ctypes.HRESULT, ctypes.POINTER(_RECT))(el, ctypes.byref(rect)) == 0:
        x = float(rect.left)
        y = float(rect.top)
        w = float(max(0, rect.right - rect.left))
        h = float(max(0, rect.bottom - rect.top))

    return AXElement(role=role, title=title, x=x, y=y, w=w, h=h)


def element_chain(gx: float, gy: float, depth: int = 4) -> list[AXElement]:
    """Return the Windows UI Automation element at (gx, gy) plus up to `depth` ancestors."""
    if sys.platform != "win32":
        return []
    ensure_dpi_aware()
    ole32 = ctypes.windll.ole32
    hr_init = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
    # S_OK (0) or S_FALSE (1) mean we should pair with CoUninitialize; RPC_E_CHANGED_MODE means already initialized.
    should_uninit = hr_init in (0, 1)
    uia = ctypes.c_void_p()
    walker = ctypes.c_void_p()
    elems: list[ctypes.c_void_p] = []
    try:
        clsid = (ctypes.c_ubyte * 16).from_buffer_copy(_CLSID_CUIAutomation)
        iid = (ctypes.c_ubyte * 16).from_buffer_copy(_IID_IUIAutomation)
        hr = ole32.CoCreateInstance(clsid, None, _CLSCTX_INPROC_SERVER, iid, ctypes.byref(uia))
        if hr != 0 or not uia.value:
            return []

        el = ctypes.c_void_p()
        pt = _POINT(int(round(gx)), int(round(gy)))
        el_from_pt = _vcall(uia, 7, ctypes.HRESULT, _POINT, ctypes.POINTER(ctypes.c_void_p))
        if el_from_pt(uia, pt, ctypes.byref(el)) != 0 or not el.value:
            return []
        elems.append(el)
        chain = [_describe_element(el)]

        get_walker = _vcall(uia, 14, ctypes.HRESULT, ctypes.POINTER(ctypes.c_void_p))
        if get_walker(uia, ctypes.byref(walker)) == 0 and walker.value:
            cur = el
            for _ in range(depth):
                parent = ctypes.c_void_p()
                if (
                    _vcall(walker, 3, ctypes.HRESULT, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                        walker, cur, ctypes.byref(parent)
                    )
                    != 0
                    or not parent.value
                ):
                    break
                elems.append(parent)
                desc = _describe_element(parent)
                if desc.role == "Window" and not desc.title:
                    break
                chain.append(desc)
                cur = parent
                if desc.role == "Window":
                    break
        return chain
    except Exception:
        return []
    finally:
        for e in elems:
            _release(e)
        _release(walker)
        _release(uia)
        if should_uninit:
            ole32.CoUninitialize()
