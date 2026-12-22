"""Tests for Windows target binding and UI Automation.

Most tests use a strict fake Win32/UIA tree so privacy, walk bounds, stale
checks, and no-foreground guarantees are observable on every platform. The
last test drives real ``uiautomation`` against a controlled native Win32
window created by this test process; it never touches a third-party app.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from freefall import windows_accessibility as wa
from freefall.commands import Command

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL_SCHEMA = json.loads(
    (ROOT / "protocol" / "freefall-protocol.v1.json").read_text(encoding="utf-8")
)
AX_ELEMENT_SCHEMA = PROTOCOL_SCHEMA["$defs"]["AXElement"]


# --------------------------------------------------------------- Win32 fake


class FakeRect:
    def __init__(self, x: int, y: int, width: int, height: int) -> None:
        self.left = x
        self.top = y
        self.right = x + width
        self.bottom = y + height


class FakeWin32:
    """Minimal Win32 metadata double; logs reads of window text/rects."""

    def __init__(
        self,
        windows: list[dict[str, Any]],
        processes: dict[int, tuple[int, str] | None],
        *,
        foreground: int = 0,
    ) -> None:
        self.order = [
            int(window["hwnd"])
            for window in windows
            if window.get("top_level", True)
        ]
        self.windows = {int(window["hwnd"]): dict(window) for window in windows}
        self.processes = dict(processes)
        self.foreground = int(foreground)
        self.calls: dict[str, list[int]] = {
            "text": [],
            "rect": [],
            "visible": [],
            "iconic": [],
            "cloaked": [],
        }

    def enum_top_windows(self) -> list[int]:
        return list(self.order)

    def enum_child_windows(self, hwnd: int) -> list[int]:
        return list(self.windows[int(hwnd)].get("children", ()))

    def is_window_visible(self, hwnd: int) -> bool:
        hwnd = int(hwnd)
        self.calls["visible"].append(hwnd)
        window = self.windows.get(hwnd)
        return bool(window and window.get("visible", True))

    def is_iconic(self, hwnd: int) -> bool:
        hwnd = int(hwnd)
        self.calls["iconic"].append(hwnd)
        window = self.windows.get(hwnd)
        return bool(window and window.get("iconic", False))

    def is_cloaked(self, hwnd: int) -> bool:
        hwnd = int(hwnd)
        self.calls["cloaked"].append(hwnd)
        window = self.windows.get(hwnd)
        return bool(window and window.get("cloaked", False))

    def window_pid(self, hwnd: int) -> int:
        return int(self.windows[int(hwnd)]["pid"])

    def window_class(self, hwnd: int) -> str:
        return str(self.windows[int(hwnd)].get("class", "FixtureWindow"))

    def window_text(self, hwnd: int) -> str:
        hwnd = int(hwnd)
        self.calls["text"].append(hwnd)
        return str(self.windows[hwnd].get("title", ""))

    def window_rect(self, hwnd: int) -> tuple[int, int, int, int]:
        hwnd = int(hwnd)
        self.calls["rect"].append(hwnd)
        window = self.windows[hwnd]
        return (
            int(window["x"]),
            int(window["y"]),
            int(window["x"]) + int(window["w"]),
            int(window["y"]) + int(window["h"]),
        )

    def foreground_hwnd(self) -> int:
        return self.foreground

    def process_start_time(self, pid: int) -> int | None:
        info = self.processes.get(pid)
        return info[0] if info is not None else None

    def process_image_path(self, pid: int) -> str | None:
        info = self.processes.get(pid)
        return info[1] if info is not None else None


def _window(
    hwnd: int,
    pid: int,
    title: str,
    *,
    x: int = 0,
    y: int = 0,
    w: int = 400,
    h: int = 200,
    **extra: Any,
) -> dict[str, Any]:
    if "class_" in extra:
        extra["class"] = extra.pop("class_")
    return {"hwnd": hwnd, "pid": pid, "title": title, "x": x, "y": y, "w": w, "h": h, **extra}


# ---------------------------------------------------------------- UIA fakes


class InvokePattern:
    def __init__(self, fallback: Any = None) -> None:
        self.calls: list[float] = []
        self.succeed = True
        self.on_invoke = fallback

    def Invoke(self, waitTime: float = 0.5) -> bool:
        self.calls.append(waitTime)
        if self.succeed and self.on_invoke:
            self.on_invoke()
        return self.succeed


class TogglePattern:
    def __init__(self) -> None:
        self.calls: list[float] = []
        self.succeed = True

    def Toggle(self, waitTime: float = 0.5) -> bool:
        self.calls.append(waitTime)
        return self.succeed


class SelectionItemPattern:
    def __init__(self) -> None:
        self.calls: list[float] = []
        self.succeed = True

    def Select(self, waitTime: float = 0.5) -> bool:
        self.calls.append(waitTime)
        return self.succeed


class ExpandCollapsePattern:
    def __init__(self, state: int = 0) -> None:
        self.ExpandCollapseState = state
        self.expand_calls: list[float] = []
        self.collapse_calls: list[float] = []
        self.succeed = True

    def Expand(self, waitTime: float = 0.5) -> bool:
        self.expand_calls.append(waitTime)
        if self.succeed:
            self.ExpandCollapseState = 1
        return self.succeed

    def Collapse(self, waitTime: float = 0.5) -> bool:
        self.collapse_calls.append(waitTime)
        if self.succeed:
            self.ExpandCollapseState = 0
        return self.succeed


class ValuePattern:
    def __init__(
        self,
        value: str = "",
        *,
        readonly: bool = False,
        on_set: Any = None,
    ) -> None:
        self._value = value
        self.IsReadOnly = readonly
        self.on_set = on_set
        self.reads = 0
        self.set_calls: list[tuple[str, float]] = []
        self.succeed = True

    @property
    def Value(self) -> str:
        self.reads += 1
        return self._value

    def SetValue(self, value: str, waitTime: float = 0.5) -> bool:
        self.set_calls.append((value, waitTime))
        if not self.succeed:
            return False
        self._value = value
        if self.on_set:
            self.on_set(value)
        return True


class _FakeTextRange:
    def __init__(self, pattern: "TextPattern") -> None:
        self._pattern = pattern

    def GetText(self, maxLength: int = -1) -> str:
        self._pattern.reads += 1
        text = self._pattern.text
        if maxLength >= 0:
            return text[:maxLength]
        return text


class TextPattern:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.reads = 0

    @property
    def DocumentRange(self) -> _FakeTextRange:
        return _FakeTextRange(self)


class LegacyIAccessiblePattern:
    def __init__(self, value: str = "", *, on_set: Any = None) -> None:
        self._value = value
        self.on_set = on_set
        self.reads = 0
        self.set_calls: list[tuple[str, float]] = []
        self.default_calls: list[float] = []
        self.succeed = True

    @property
    def Value(self) -> str:
        self.reads += 1
        return self._value

    def SetValue(self, value: str, waitTime: float = 0.5) -> bool:
        self.set_calls.append((value, waitTime))
        if not self.succeed:
            return False
        self._value = value
        if self.on_set:
            self.on_set(value)
        return True

    def DoDefaultAction(self, waitTime: float = 0.5) -> bool:
        self.default_calls.append(waitTime)
        return self.succeed


class ScrollPattern:
    def __init__(
        self,
        *,
        horizontal: bool = True,
        vertical: bool = True,
    ) -> None:
        self.HorizontallyScrollable = horizontal
        self.VerticallyScrollable = vertical
        self.calls: list[tuple[int, int, float]] = []
        self.succeed = True

    def Scroll(
        self,
        horizontalAmount: int,
        verticalAmount: int,
        waitTime: float = 0.5,
    ) -> bool:
        self.calls.append((horizontalAmount, verticalAmount, waitTime))
        return self.succeed


class FakeControl:
    """UIA Control double with strict access logging and linked siblings."""

    def __init__(
        self,
        *,
        pid: int = 42,
        control_type: int = 50000,
        name: str = "",
        automation_id: str = "",
        enabled: bool = True,
        rect: tuple[int, int, int, int] = (0, 0, 10, 10),
        is_password: bool = False,
        runtime_id: tuple[int, ...] = (42, 1),
        patterns: dict[int, Any] | None = None,
        focused: bool = False,
        label: str = "",
        log: list[tuple[str, str]] | None = None,
    ) -> None:
        self._pid = pid
        self._control_type = control_type
        self._name = name
        self._automation_id = automation_id
        self._enabled = enabled
        self._rect = FakeRect(*rect)
        self._is_password = is_password
        self._runtime_id = runtime_id
        self._patterns = dict(patterns or {})
        self._focused = focused
        self.label = label or name or f"control-{control_type}"
        self.log = log if log is not None else []
        self._first_child: FakeControl | None = None
        self._next_sibling: FakeControl | None = None
        self._children: list[FakeControl] = []
        self.focus_calls = 0
        self.focus_succeed = True
        self.get_children_calls = 0

    def add_children(self, *children: "FakeControl") -> "FakeControl":
        self._children = list(children)
        for index, child in enumerate(children):
            child._next_sibling = (
                children[index + 1] if index + 1 < len(children) else None
            )
        self._first_child = children[0] if children else None
        return self

    @property
    def ProcessId(self) -> int:
        self.log.append((self.label, "ProcessId"))
        return self._pid

    @property
    def IsPassword(self) -> bool:
        self.log.append((self.label, "IsPassword"))
        return self._is_password

    @property
    def ControlType(self) -> int:
        self.log.append((self.label, "ControlType"))
        return self._control_type

    @property
    def BoundingRectangle(self) -> FakeRect:
        self.log.append((self.label, "BoundingRectangle"))
        return self._rect

    @property
    def Name(self) -> str:
        self.log.append((self.label, "Name"))
        return self._name

    @property
    def AutomationId(self) -> str:
        self.log.append((self.label, "AutomationId"))
        return self._automation_id

    @property
    def IsEnabled(self) -> bool:
        self.log.append((self.label, "IsEnabled"))
        return self._enabled

    @property
    def HasKeyboardFocus(self) -> bool:
        self.log.append((self.label, "HasKeyboardFocus"))
        return self._focused

    def GetRuntimeId(self) -> list[int]:
        self.log.append((self.label, "GetRuntimeId"))
        return list(self._runtime_id)

    def GetPattern(self, pattern_id: int) -> Any | None:
        self.log.append((self.label, f"GetPattern:{pattern_id}"))
        return self._patterns.get(pattern_id)

    def SetFocus(self) -> bool:
        self.focus_calls += 1
        if self.focus_succeed:
            self._focused = True
        return self.focus_succeed

    def GetFirstChildControl(self) -> "FakeControl | None":
        return self._first_child

    def GetNextSiblingControl(self) -> "FakeControl | None":
        return self._next_sibling

    def GetChildren(self) -> list["FakeControl"]:
        self.get_children_calls += 1
        return list(self._children)

    def GetClickablePoint(self) -> tuple[int, int, bool]:
        raise AssertionError("mouse/pointer lookup is forbidden in accessibility code")


class FakeAuto:
    def __init__(self, roots: dict[int, Any]) -> None:
        self.roots = dict(roots)
        self.init_calls = 0
        self.resolved_handles: list[int] = []

    def InitializeUIAutomationInCurrentThread(self) -> None:
        self.init_calls += 1

    def ControlFromHandle(self, hwnd: int) -> Any | None:
        self.resolved_handles.append(int(hwnd))
        return self.roots.get(int(hwnd))


DEFAULT_REGION = [100, 100, 400, 200]
DEFAULT_SIZE = [800, 400]


def _make_accessibility(
    *children: FakeControl,
    root_rect: tuple[int, int, int, int] = (100, 100, 400, 200),
    target_start: int = 1000,
    log: list[tuple[str, str]] | None = None,
) -> tuple[wa.Accessibility, wa.Target, FakeAuto, FakeWin32, FakeControl]:
    root = FakeControl(
        pid=42,
        control_type=50032,
        name="Fixture App",
        rect=root_rect,
        runtime_id=(42, 10),
        label="Root",
        log=log,
    )
    root.add_children(*children)
    api = FakeWin32(
        [
            _window(
                10,
                42,
                "Fixture App",
                x=root_rect[0],
                y=root_rect[1],
                w=root_rect[2],
                h=root_rect[3],
            )
        ],
        {42: (target_start, r"C:\Apps\Fixture.EXE")},
    )
    auto = FakeAuto({10: root})
    accessibility = wa.Accessibility(
        uiautomation_module=auto,
        win32_api=api,
    )
    target = wa.Target(pid=42, start_time=target_start, name="Fixture.EXE")
    return accessibility, target, auto, api, root


# ------------------------------------------------- targets and window tests


def test_target_discovery_validation_and_window_privacy():
    windows = [
        _window(1, 42, "Fixture App", x=100, y=100, w=400, h=200),
        _window(2, 42, "Fixture Minimized", iconic=True),
        _window(3, 42, "Fixture Cloaked", cloaked=True),
        _window(4, 43, "Other App", class_="FixtureWindow"),
        _window(5, 49, "", class_="WorkerW"),
        _window(
            6,
            500,
            "Calculator Frame",
            class_="ApplicationFrameWindow",
            children=[7],
            x=20,
            y=30,
            w=310,
            h=420,
        ),
        _window(
            7,
            44,
            "",
            class_="Windows.UI.Core.CoreWindow",
            top_level=False,
        ),
        _window(8, 46, "Exited App"),
        _window(9, 47, "Minimized App", iconic=True),
        _window(10, 48, "Foreground App", x=10, y=20, w=300, h=250),
        _window(11, 42, "Fixture Second", x=520, y=100, w=200, h=100),
    ]
    processes: dict[int, tuple[int, str] | None] = {
        42: (1000, r"C:\Apps\Fixture.EXE"),
        43: (2000, r"C:\Apps\Other.exe"),
        44: (4000, r"C:\Program Files\WindowsApps\CalcApp.exe"),
        46: None,
        47: (7000, r"C:\Apps\Minimized.exe"),
        48: (8000, r"C:\Apps\Foreground.exe"),
        49: (9000, r"C:\Windows\explorer.exe"),
        500: (5000, r"C:\Windows\System32\ApplicationFrameHost.exe"),
    }
    api = FakeWin32(windows, processes, foreground=10)
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(wa, "_win32_api", lambda: api)
    try:
        targets = wa.list_targets()
        assert [target.pid for target in targets] == [42, 43, 44, 47, 48]
        assert targets[0] == wa.Target(42, 1000, "Fixture.EXE")
        assert targets[2] == wa.Target(44, 4000, "CalcApp.exe")
        assert all(target.pid != 500 for target in targets)

        assert wa.resolve_target(42).pid == 42
        assert wa.resolve_target("44") == wa.Target(44, 4000, "CalcApp.exe")
        assert wa.resolve_target("fixture").pid == 42
        assert wa.resolve_target("Fixture.EXE").pid == 42
        assert wa.resolve_target(r"C:\Apps\Fixture.EXE").pid == 42
        assert wa.resolve_target("Foreground App").pid == 48
        with pytest.raises(LookupError):
            wa.resolve_target("not-running")
        with pytest.raises(LookupError):
            wa.resolve_target(True)

        fixture_target = wa.Target(42, 1000, "Fixture.EXE")
        assert wa.validate_target(fixture_target) is True
        assert wa.validate_target(wa.Target(42, 999, "Fixture.EXE")) is False
        assert wa.validate_target(wa.Target(46, 6000, "Exited.exe")) is False
        assert wa.validate_target(wa.Target(0, 1, "Invalid")) is False

        api.calls["text"].clear()
        api.calls["rect"].clear()
        windows_for_target = wa.target_windows(fixture_target)
        assert windows_for_target == [
            {
                "hwnd": 1,
                "pid": 42,
                "title": "Fixture App",
                "x": 100,
                "y": 100,
                "w": 400,
                "h": 200,
            },
            {
                "hwnd": 11,
                "pid": 42,
                "title": "Fixture Second",
                "x": 520,
                "y": 100,
                "w": 200,
                "h": 100,
            },
        ]
        assert set(api.calls["text"]).isdisjoint({2, 3, 4, 5, 6, 7, 8, 9, 10})
        assert set(api.calls["rect"]).isdisjoint({2, 3, 4, 5, 6, 7, 8, 9, 10})

        calculator = wa.Target(44, 4000, "CalcApp.exe")
        assert wa.target_windows(calculator) == [
            {
                "hwnd": 6,
                "pid": 44,
                "title": "Calculator Frame",
                "x": 20,
                "y": 30,
                "w": 310,
                "h": 420,
            }
        ]
        assert wa.target_windows(wa.Target(42, 1, "Fixture.EXE")) == []

        assert wa.frontmost_target() == wa.Target(48, 8000, "Foreground.exe")
        api.foreground = 6
        assert wa.frontmost_target() == wa.Target(44, 4000, "CalcApp.exe")
        api.foreground = 3  # cloaked
        assert wa.frontmost_target() is None
        api.foreground = 0
        assert wa.frontmost_target() is None
    finally:
        monkeypatch.undo()


def test_non_windows_target_functions_fail_closed(monkeypatch):
    class NotWindows:
        platform = "linux"

    monkeypatch.setattr(wa, "sys", NotWindows())
    monkeypatch.setattr(wa, "_WIN32_API", None)
    assert wa.list_targets() == []
    assert wa.validate_target(wa.Target(42, 1000, "x")) is False
    assert wa.target_windows(wa.Target(42, 1000, "x")) == []
    assert wa.frontmost_target() is None
    with pytest.raises(LookupError):
        wa.resolve_target(42)


# ------------------------------------------------------- elements / privacy


def test_elements_maps_protocol_roles_values_order_and_passes_privacy_gate():
    log: list[tuple[str, str]] = []
    value_pattern = ValuePattern("Jev")
    legacy_for_edit = LegacyIAccessiblePattern("wrong")
    text_pattern = TextPattern("From TextPattern")
    legacy_pattern = LegacyIAccessiblePattern("From Legacy")
    welcome_text = TextPattern("Welcome Text")

    apply_button = FakeControl(
        name="Apply",
        automation_id="apply",
        rect=(150, 120, 100, 30),
        runtime_id=(42, 101),
        label="Apply",
        log=log,
    )
    name_edit = FakeControl(
        control_type=50004,
        name="Name",
        automation_id="102",
        rect=(250, 120, 100, 30),
        runtime_id=(42, 102),
        patterns={10002: value_pattern, 10018: legacy_for_edit},
        label="NameEdit",
        log=log,
    )
    notes_edit = FakeControl(
        control_type=50004,
        name="Notes",
        automation_id="notes",
        rect=(150, 230, 100, 20),
        runtime_id=(42, 103),
        patterns={10014: text_pattern},
        label="NotesEdit",
        log=log,
    )
    legacy_edit = FakeControl(
        control_type=50004,
        name="Legacy",
        automation_id="legacy",
        rect=(250, 230, 100, 20),
        runtime_id=(42, 104),
        patterns={10018: legacy_pattern},
        label="LegacyEdit",
        log=log,
    )
    disabled_button = FakeControl(
        name="Later",
        automation_id="later",
        enabled=False,
        rect=(150, 160, 100, 30),
        runtime_id=(42, 105),
        label="Later",
        log=log,
    )
    welcome_label = FakeControl(
        control_type=50020,
        name="Welcome",
        automation_id="welcome",
        rect=(150, 200, 100, 20),
        runtime_id=(42, 106),
        patterns={10014: welcome_text},
        label="Welcome",
        log=log,
    )

    password_child = FakeControl(
        name="Secret Child",
        automation_id="secret-child",
        rect=(250, 200, 100, 20),
        runtime_id=(42, 108),
        label="PasswordChild",
        log=log,
    )
    password = FakeControl(
        control_type=50004,
        name="Password Name",
        automation_id="secret-id",
        rect=(250, 200, 100, 20),
        is_password=True,
        runtime_id=(42, 107),
        patterns={10002: ValuePattern("hunter2")},
        label="Password",
        log=log,
    ).add_children(password_child)

    foreign_child = FakeControl(
        pid=99,
        name="Foreign Child",
        rect=(250, 160, 100, 30),
        runtime_id=(99, 2),
        label="ForeignChild",
        log=log,
    )
    foreign = FakeControl(
        pid=99,
        name="Foreign Name",
        rect=(250, 160, 100, 30),
        runtime_id=(99, 1),
        label="Foreign",
        log=log,
    ).add_children(foreign_child)

    zero_width = FakeControl(
        name="Zero",
        rect=(150, 150, 0, 0),
        runtime_id=(42, 109),
        label="Zero",
        log=log,
    )
    outside = FakeControl(
        name="Outside",
        rect=(900, 900, 20, 20),
        runtime_id=(42, 110),
        label="Outside",
        log=log,
    )
    group = FakeControl(
        control_type=50026,
        name="Container",
        rect=(100, 100, 400, 200),
        runtime_id=(42, 11),
        label="Group",
        log=log,
    ).add_children(
        apply_button,
        name_edit,
        notes_edit,
        legacy_edit,
        disabled_button,
        welcome_label,
        password,
        foreign,
        zero_width,
        outside,
    )
    accessibility, target, auto, api, root = _make_accessibility(group, log=log)

    elements = accessibility.elements(target, DEFAULT_REGION, DEFAULT_SIZE)
    assert auto.resolved_handles == [10]
    assert [element["role"] for element in elements] == [
        "AXButton",
        "AXTextField",
        "AXTextField",
        "AXTextField",
        "AXButton",
        "AXStaticText",
    ]
    assert [element["title"] for element in elements] == [
        "Apply",
        "Name",
        "Notes",
        "Legacy",
        "Later",
        "Welcome",
    ]
    assert [element["n"] for element in elements] == [1, 2, 3, 4, 5, 6]
    assert elements[0] == {
        "n": 1,
        "role": "AXButton",
        "title": "Apply",
        "id": "apply",
        "value": "",
        "enabled": True,
        "x": 100,
        "y": 40,
        "w": 200,
        "h": 60,
    }
    assert elements[1]["x"] == 300
    assert elements[1]["y"] == 40
    assert elements[1]["w"] == 200
    assert elements[1]["h"] == 60
    assert elements[1]["value"] == "Jev"
    assert elements[2]["value"] == "From TextPattern"
    assert elements[3]["value"] == "From Legacy"
    assert elements[4]["enabled"] is False
    assert elements[4]["x"] == 100
    assert elements[4]["y"] == 120
    assert elements[5]["value"] == "Welcome Text"
    assert value_pattern.reads == 1
    assert legacy_for_edit.reads == 0
    assert text_pattern.reads >= 1
    assert legacy_pattern.reads == 1
    assert welcome_text.reads >= 1

    # Every returned dict is a strict protocol AXElement.
    validator = jsonschema.Draft202012Validator(AX_ELEMENT_SCHEMA)
    for element in elements:
        validator.validate(element)

    serialized = json.dumps(elements, ensure_ascii=False)
    assert "hunter2" not in serialized
    assert "Password Name" not in serialized
    assert "Secret Child" not in serialized
    assert "Foreign Name" not in serialized
    assert "Foreign Child" not in serialized

    password_reads = [prop for label, prop in log if label == "Password"]
    assert password_reads == ["ProcessId", "IsPassword"]
    assert [entry for entry in log if entry[0] == "PasswordChild"] == []
    assert [prop for label, prop in log if label == "Foreign"] == ["ProcessId"]
    assert [entry for entry in log if entry[0] == "ForeignChild"] == []
    assert any(label == "Root" and prop == "ProcessId" for label, prop in log)

    assert accessibility.elements(
        wa.Target(42, 999, "Fixture.EXE"),
        DEFAULT_REGION,
        DEFAULT_SIZE,
    ) == []
    assert accessibility.elements(target, [0, 0, 0, 100], DEFAULT_SIZE) == []


def test_walk_is_bounded_to_4000_nodes_and_depth_64():
    # Wide tree: the root plus 3999 children are visited out of 5000.
    wide_log: list[tuple[str, str]] = []
    children = [
        FakeControl(
            name=f"Button {index}",
            rect=(110 + (index % 4), 110 + (index % 20), 20, 20),
            runtime_id=(42, 1000 + index),
            label=f"B{index}",
            log=wide_log,
        )
        for index in range(5000)
    ]
    wide_root = FakeControl(
        control_type=50032,
        name="Wide",
        rect=(100, 100, 400, 200),
        runtime_id=(42, 10),
        label="WideRoot",
        log=wide_log,
    ).add_children(*children)
    api = FakeWin32([_window(10, 42, "Wide")], {42: (1000, r"C:\Apps\Wide.exe")})
    auto = FakeAuto({10: wide_root})
    accessibility = wa.Accessibility(uiautomation_module=auto, win32_api=api)
    target = wa.Target(42, 1000, "Wide.exe")
    elements = accessibility.elements(target, DEFAULT_REGION, DEFAULT_SIZE)
    assert len(elements) == wa.MAX_ELEMENTS == 150
    visited = sum(1 for _label, prop in wide_log if prop == "ProcessId")
    assert visited == wa.MAX_NODES == 4000

    # Deep tree: depth 64 is processed, depth 65 is never touched.
    deep_log: list[tuple[str, str]] = []
    chain: list[FakeControl] = []
    for depth in range(66):
        is_button = depth >= 64
        chain.append(
            FakeControl(
                control_type=50000 if is_button else (50032 if depth == 0 else 50026),
                name=f"At depth {depth}" if is_button else "",
                rect=(100, 100, 400, 200),
                runtime_id=(42, 2000 + depth),
                label=f"D{depth}",
                log=deep_log,
            )
        )
        if depth:
            chain[depth - 1].add_children(chain[depth])

    api = FakeWin32([_window(10, 42, "Deep")], {42: (1000, r"C:\Apps\Deep.exe")})
    auto = FakeAuto({10: chain[0]})
    accessibility = wa.Accessibility(uiautomation_module=auto, win32_api=api)
    elements = accessibility.elements(target, DEFAULT_REGION, DEFAULT_SIZE)
    assert [element["title"] for element in elements] == ["At depth 64"]
    visited = sum(1 for _label, prop in deep_log if prop == "ProcessId")
    assert visited == 65  # depths 0..64 inclusive
    assert not any(label == "D65" for label, _prop in deep_log)


# ----------------------------------------------------------- act / stale


def test_act_uses_patterns_without_pointer_or_foreground_focus():
    button_invoke = InvokePattern()
    button = FakeControl(
        name="Apply",
        automation_id="apply",
        rect=(150, 120, 100, 30),
        runtime_id=(42, 201),
        patterns={10000: button_invoke},
        label="Apply",
    )
    edit_value = ValuePattern("Jev")
    edit_legacy = LegacyIAccessiblePattern("wrong")
    edit = FakeControl(
        control_type=50004,
        name="Name",
        automation_id="102",
        rect=(260, 120, 100, 30),
        runtime_id=(42, 202),
        patterns={10002: edit_value, 10018: edit_legacy},
        label="Edit",
    )
    readonly_value = ValuePattern("Fixed", readonly=True)
    readonly = FakeControl(
        control_type=50004,
        name="ReadOnly",
        automation_id="ro",
        rect=(150, 160, 100, 30),
        runtime_id=(42, 203),
        patterns={10002: readonly_value},
        label="ReadOnly",
    )
    legacy_edit_value = LegacyIAccessiblePattern("Legacy")
    legacy_edit_text = TextPattern("Legacy")

    def update_legacy_text(new_value: str) -> None:
        legacy_edit_value._value = new_value
        legacy_edit_text.text = new_value

    legacy_edit_value.on_set = update_legacy_text
    legacy_edit = FakeControl(
        control_type=50004,
        name="LegacyEdit",
        automation_id="legacy",
        rect=(260, 160, 100, 30),
        runtime_id=(42, 204),
        patterns={10014: legacy_edit_text, 10018: legacy_edit_value},
        label="LegacyEdit",
    )
    text_only_edit = FakeControl(
        control_type=50004,
        name="TextOnly",
        automation_id="text-only",
        rect=(150, 190, 100, 25),
        runtime_id=(42, 205),
        patterns={10014: TextPattern("Read only text")},
        label="TextOnly",
    )
    focus_target = FakeControl(
        name="Focusable",
        automation_id="focus",
        rect=(260, 190, 100, 25),
        runtime_id=(42, 206),
        label="Focusable",
    )
    accessibility, target, _auto, _api, _root = _make_accessibility(
        button,
        edit,
        readonly,
        legacy_edit,
        text_only_edit,
        focus_target,
    )
    elements = accessibility.elements(target, DEFAULT_REGION, DEFAULT_SIZE)
    by_title = {element["title"]: element for element in elements}

    result = accessibility.act(target, by_title["Apply"], "el_press")
    assert result == {"ok": True, "via": "ax-press"}
    assert button_invoke.calls == [0]
    assert button.focus_calls == 0

    result = accessibility.act(target, by_title["Name"], "el_type", "2")
    assert result == {"ok": True, "via": "ax-value"}
    assert edit_value.Value == "Jev2"
    assert edit_value.set_calls == [("Jev2", 0)]
    assert edit_legacy.set_calls == []
    assert edit.focus_calls == 0

    result = accessibility.act(target, by_title["ReadOnly"], "el_type", "x")
    assert result == {"ok": False, "error": "no_ax_action: the field is read-only"}
    assert readonly_value.set_calls == []

    result = accessibility.act(target, by_title["LegacyEdit"], "el_type", "!")
    assert result == {"ok": True, "via": "ax-value"}
    assert legacy_edit_value.set_calls == [("Legacy!", 0)]
    assert legacy_edit_value._value == "Legacy!"
    assert legacy_edit_text.text == "Legacy!"

    result = accessibility.act(target, by_title["TextOnly"], "el_type", "x")
    assert result == {
        "ok": False,
        "error": "no_ax_action: the element has no non-activating text setter",
    }
    assert text_only_edit.focus_calls == 0

    result = accessibility.act(target, by_title["Focusable"], "el_focus")
    assert result == {"ok": True, "via": "ax-focus"}
    assert focus_target.focus_calls == 1
    assert edit.focus_calls == 0

    assert accessibility.act(target, by_title["Apply"], "el_type", "") == {
        "ok": False,
        "error": "bad_command: type text is required",
    }
    assert accessibility.act(target, by_title["Apply"], "el_nope")["ok"] is False


def test_act_checks_runtime_id_role_name_and_bounds_as_stale_target():
    invoke = InvokePattern()
    button = FakeControl(
        name="Apply",
        automation_id="apply",
        rect=(150, 120, 100, 30),
        runtime_id=(42, 301),
        patterns={10000: invoke},
        label="Button",
    )
    edit = FakeControl(
        control_type=50004,
        name="Name",
        automation_id="102",
        rect=(260, 120, 100, 30),
        runtime_id=(42, 302),
        patterns={10002: ValuePattern("Jev")},
        label="Edit",
    )
    accessibility, target, _auto, _api, _root = _make_accessibility(button, edit)
    elements = accessibility.elements(target, DEFAULT_REGION, DEFAULT_SIZE)
    by_title = {element["title"]: element for element in elements}
    button_element = by_title["Apply"]
    edit_element = by_title["Name"]

    # A changed RuntimeId cannot be the element previously listed.
    button._runtime_id = (42, 999)
    assert accessibility.act(target, button_element, "el_press") == {
        "ok": False,
        "error": "stale_target",
    }
    assert invoke.calls == []
    button._runtime_id = (42, 301)

    # The live name changed.
    edit._name = "Name Changed"
    assert accessibility.act(target, edit_element, "el_type", "x") == {
        "ok": False,
        "error": "stale_target",
    }
    edit._name = "Name"

    # Moving by more than the one-pixel rounding tolerance is stale.
    button._rect = FakeRect(152, 120, 100, 30)
    assert accessibility.act(target, button_element, "el_press") == {
        "ok": False,
        "error": "stale_target",
    }
    button._rect = FakeRect(150, 120, 100, 30)

    # Tampering with a listed name/role/bounds fails the snapshot lookup.
    tampered = dict(button_element)
    tampered["title"] = "Different"
    assert accessibility.act(target, tampered, "el_press") == {
        "ok": False,
        "error": "stale_target",
    }
    tampered_role = dict(button_element)
    tampered_role["role"] = "AXLink"
    assert accessibility.act(target, tampered_role, "el_press") == {
        "ok": False,
        "error": "stale_target",
    }
    tampered_bounds = dict(button_element)
    tampered_bounds["w"] = 101
    assert accessibility.act(target, tampered_bounds, "el_press") == {
        "ok": False,
        "error": "stale_target",
    }

    # With the original snapshot restored, the same control works again.
    assert accessibility.act(target, button_element, "el_press") == {
        "ok": True,
        "via": "ax-press",
    }
    assert invoke.calls == [0]

    # A live control that became disabled is refused.
    button._enabled = False
    assert accessibility.act(target, button_element, "el_press") == {
        "ok": False,
        "error": "element_disabled",
    }
    assert accessibility.act(
        wa.Target(42, 999, "Fixture.EXE"),
        button_element,
        "el_press",
    ) == {"ok": False, "error": "invalid_target"}


def test_role_specific_press_patterns_and_legacy_fallback():
    toggle = TogglePattern()
    checkbox = FakeControl(
        control_type=50002,
        name="Accept",
        rect=(110, 110, 50, 25),
        runtime_id=(42, 1),
        patterns={10015: toggle},
    )
    selection = SelectionItemPattern()
    tab = FakeControl(
        control_type=50019,
        name="Details",
        rect=(170, 110, 50, 25),
        runtime_id=(42, 2),
        patterns={10010: selection},
    )
    expand = ExpandCollapsePattern(state=0)
    combo = FakeControl(
        control_type=50003,
        name="Choice",
        rect=(230, 110, 50, 25),
        runtime_id=(42, 3),
        patterns={10005: expand},
    )
    legacy = LegacyIAccessiblePattern()
    legacy_button = FakeControl(
        name="Legacy Button",
        rect=(290, 110, 50, 25),
        runtime_id=(42, 4),
        patterns={10018: legacy},
    )
    accessibility, target, _auto, _api, _root = _make_accessibility(
        checkbox,
        tab,
        combo,
        legacy_button,
    )
    elements = accessibility.elements(target, DEFAULT_REGION, DEFAULT_SIZE)
    by_title = {element["title"]: element for element in elements}

    assert accessibility.act(target, by_title["Accept"], "el_press") == {
        "ok": True,
        "via": "ax-press",
    }
    assert toggle.calls == [0]
    assert checkbox.focus_calls == 0

    assert accessibility.act(target, by_title["Details"], "el_press") == {
        "ok": True,
        "via": "ax-press",
    }
    assert selection.calls == [0]

    assert accessibility.act(target, by_title["Choice"], "el_press") == {
        "ok": True,
        "via": "ax-press",
    }
    assert expand.expand_calls == [0]
    assert expand.ExpandCollapseState == 1

    assert accessibility.act(target, by_title["Legacy Button"], "el_press") == {
        "ok": True,
        "via": "ax-press",
    }
    assert legacy.default_calls == [0]
    assert all(
        control.focus_calls == 0
        for control in (checkbox, tab, combo, legacy_button)
    )


# --------------------------------------------------------------- background


def test_background_click_type_scroll_uses_only_safe_uia_patterns():
    invoke = InvokePattern()
    button = FakeControl(
        control_type=50000,
        name="Go",
        automation_id="go",
        rect=(150, 120, 100, 30),
        runtime_id=(42, 401),
        patterns={10000: invoke},
        label="Go",
    )
    focused_value = ValuePattern("abc")
    focused = FakeControl(
        control_type=50004,
        name="Focused",
        automation_id="focused",
        rect=(260, 120, 100, 30),
        runtime_id=(42, 402),
        focused=True,
        patterns={10002: focused_value},
        label="Focused",
    )
    other_value = ValuePattern("other")
    other = FakeControl(
        control_type=50004,
        name="Other",
        automation_id="other",
        rect=(150, 160, 100, 30),
        runtime_id=(42, 403),
        patterns={10002: other_value},
        label="Other",
    )
    scroll = ScrollPattern(horizontal=True, vertical=True)
    listbox = FakeControl(
        control_type=50008,
        name="Items",
        automation_id="list",
        rect=(260, 160, 200, 120),
        runtime_id=(42, 404),
        patterns={10004: scroll},
        label="List",
    )
    row = FakeControl(
        control_type=50007,
        name="row one",
        automation_id="row-1",
        rect=(270, 170, 180, 30),
        runtime_id=(42, 405),
        label="Row",
    )
    listbox.add_children(row)
    accessibility, target, _auto, _api, _root = _make_accessibility(
        button,
        focused,
        other,
        listbox,
    )
    controls = (button, focused, other, listbox, row)

    # Frame center of the button: screen (150..250, 120..150) at 0.5 scale.
    click_cmd = Command(
        "click",
        {"x": 200, "y": 70, "button": "left", "count": 1},
        "click 200 70",
    )
    result = accessibility.background(
        target,
        click_cmd,
        DEFAULT_REGION,
        DEFAULT_SIZE,
    )
    assert result == {"ok": True, "via": "ax-press"}
    assert invoke.calls == [0]
    assert sum(control.focus_calls for control in controls) == 0

    right_click = Command(
        "click",
        {"x": 200, "y": 70, "button": "right", "count": 1},
        "click 200 70 right",
    )
    assert accessibility.background(
        target, right_click, DEFAULT_REGION, DEFAULT_SIZE
    )["error"].startswith("background_unsupported")
    double_click = Command(
        "click",
        {"x": 200, "y": 70, "button": "left", "count": 2},
        "click 200 70 x2",
    )
    assert accessibility.background(
        target, double_click, DEFAULT_REGION, DEFAULT_SIZE
    )["error"].startswith("background_unsupported")
    assert invoke.calls == [0]

    # Clicking the text field has no Invoke/Toggle pattern; it must refuse
    # instead of using SetFocus or SendInput.
    edit_click = Command(
        "click",
        {"x": 420, "y": 70, "button": "left", "count": 1},
        "click 420 70",
    )
    result = accessibility.background(
        target, edit_click, DEFAULT_REGION, DEFAULT_SIZE
    )
    assert result["ok"] is False
    assert result["error"].startswith("no_ax_action")
    assert sum(control.focus_calls for control in controls) == 0

    focused_element = next(
        element
        for element in accessibility.elements(target, DEFAULT_REGION, DEFAULT_SIZE)
        if element["title"] == "Focused"
    )
    result = accessibility.background(
        target,
        {
            "verb": "el_press",
            "args": {"element": focused_element},
        },
        DEFAULT_REGION,
        DEFAULT_SIZE,
    )
    assert result == {
        "ok": False,
        "error": "no_ax_action: the element has no non-activating press pattern",
    }
    assert focused.focus_calls == 0

    # Plain type uses the target's focused edit through ValuePattern.
    type_cmd = Command("type", {"text": "2"}, 'type "2"')
    result = accessibility.background(
        target, type_cmd, DEFAULT_REGION, DEFAULT_SIZE
    )
    assert result == {"ok": True, "via": "ax-value"}
    assert focused_value._value == "abc2"
    assert other_value._value == "other"
    assert focused_value.set_calls == [("abc2", 0)]
    assert row.focus_calls == 0
    assert sum(control.focus_calls for control in controls) == 0

    result = accessibility.background(
        target, 'type "z"', DEFAULT_REGION, DEFAULT_SIZE
    )
    assert result == {"ok": True, "via": "ax-value"}
    assert focused_value._value == "abc2z"

    # Element-targeted type works without stealing focus.
    elements = accessibility.elements(target, DEFAULT_REGION, DEFAULT_SIZE)
    other_element = next(
        element for element in elements if element["title"] == "Other"
    )
    result = accessibility.background(
        target,
        {
            "verb": "el_type",
            "args": {"element": other_element, "text": "!"},
        },
        DEFAULT_REGION,
        DEFAULT_SIZE,
    )
    assert result == {"ok": True, "via": "ax-value"}
    assert other_value._value == "other!"

    result = accessibility.background(
        target,
        {
            "line": f'type #{other_element["n"]} "?"',
            "element": other_element,
            "table": "t1",
        },
        DEFAULT_REGION,
        DEFAULT_SIZE,
    )
    assert result == {"ok": True, "via": "ax-value"}
    assert other_value._value == "other!?"

    # Focus cannot be promised to leave the foreground untouched.
    result = accessibility.background(
        target,
        {"verb": "el_focus", "args": {"element": other_element}},
        DEFAULT_REGION,
        DEFAULT_SIZE,
    )
    assert result["ok"] is False
    assert result["error"].startswith("background_unsupported")
    assert sum(control.focus_calls for control in controls) == 0

    # Scroll climbs from the row to its scrollable list parent.
    scroll_cmd = Command(
        "scroll",
        {"x": 500, "y": 180, "dx": 0, "dy": 120},
        "scroll 500 180 0 120",
    )
    result = accessibility.background(
        target, scroll_cmd, DEFAULT_REGION, DEFAULT_SIZE
    )
    assert result == {"ok": True, "via": "ax-scroll"}
    assert scroll.calls == [(2, 3, 0)]

    result = accessibility.background(
        target,
        Command(
            "scroll",
            {"x": 500, "y": 180, "dx": -20, "dy": -240},
            "scroll 500 180 -20 -240",
        ),
        DEFAULT_REGION,
        DEFAULT_SIZE,
    )
    assert result == {"ok": True, "via": "ax-scroll"}
    assert scroll.calls[-1] == (1, 0, 0)

    # No focused field -> refuse; never focus a fallback control.
    focused._focused = False
    before_value = focused_value._value
    result = accessibility.background(
        target,
        Command("type", {"text": "x"}, 'type "x"'),
        DEFAULT_REGION,
        DEFAULT_SIZE,
    )
    assert result["ok"] is False
    assert result["error"].startswith("no_focused_element")
    assert focused_value._value == before_value
    assert sum(control.focus_calls for control in controls) == 0

    # Non-pattern keyboard/mouse commands are refused.
    press_cmd = Command("press", {"keys": ["control", "a"]}, "press control+a")
    result = accessibility.background(
        target, press_cmd, DEFAULT_REGION, DEFAULT_SIZE
    )
    assert result["ok"] is False
    assert result["error"].startswith("background_unsupported")
    assert accessibility.background(
        wa.Target(42, 999, "Fixture.EXE"),
        type_cmd,
        DEFAULT_REGION,
        DEFAULT_SIZE,
    ) == {"ok": False, "error": "invalid_target"}
    assert sum(control.focus_calls for control in controls) == 0


def test_background_click_refuses_disabled_actionable_element():
    invoke = InvokePattern()
    disabled = FakeControl(
        control_type=50000,
        name="Disabled",
        rect=(150, 120, 100, 30),
        runtime_id=(42, 501),
        enabled=False,
        patterns={10000: invoke},
        label="Disabled",
    )
    accessibility, target, *_ = _make_accessibility(disabled)
    click = Command(
        "click",
        {"x": 200, "y": 70, "button": "left", "count": 1},
        "click 200 70",
    )

    assert accessibility.background(
        target, click, DEFAULT_REGION, DEFAULT_SIZE
    ) == {"ok": False, "error": "element_disabled"}
    assert invoke.calls == []


def test_background_scroll_refuses_unscrollable_or_invalid_requests():
    scroll = ScrollPattern(horizontal=True, vertical=False)
    listbox = FakeControl(
        control_type=50008,
        name="Items",
        rect=(100, 100, 400, 200),
        runtime_id=(42, 501),
        patterns={10004: scroll},
        label="List",
    )
    accessibility, target, _auto, _api, _root = _make_accessibility(listbox)

    vertical = Command(
        "scroll",
        {"x": 400, "y": 200, "dx": 0, "dy": 120},
        "scroll 400 200 0 120",
    )
    result = accessibility.background(
        target, vertical, DEFAULT_REGION, DEFAULT_SIZE
    )
    assert result["ok"] is False
    assert result["error"].startswith("no_ax_action")
    assert scroll.calls == []

    zero = Command(
        "scroll",
        {"x": 400, "y": 200, "dx": 0, "dy": 0},
        "scroll 400 200 0 0",
    )
    assert accessibility.background(
        target, zero, DEFAULT_REGION, DEFAULT_SIZE
    )["error"].startswith("bad_command")

    outside = Command(
        "click",
        {"x": 900, "y": 70, "button": "left", "count": 1},
        "click 900 70",
    )
    assert accessibility.background(
        target, outside, DEFAULT_REGION, DEFAULT_SIZE
    )["error"].startswith("bad_command")

    assert accessibility.background(
        target, vertical, [0, 0, 0, 0], DEFAULT_SIZE
    )["error"].startswith("bad_command")
    assert accessibility.background(
        target, "not-a-command", DEFAULT_REGION, DEFAULT_SIZE
    )["error"].startswith("bad_command")


# ------------------------------------------------------ real UIA integration


def _load_native_fixture():
    path = ROOT / "tests" / "fixtures" / "windows_fixture.py"
    spec = importlib.util.spec_from_file_location(
        "_freefall_windows_accessibility_fixture",
        path,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.NativeFixture


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only real UIA test")
def test_real_uiautomation_roundtrip_against_controlled_native_window():
    NativeFixture = _load_native_fixture()
    fixture = NativeFixture().start()
    try:
        target = wa.resolve_target(os.getpid())
        assert target.pid == os.getpid()
        assert wa.validate_target(target) is True
        assert any(item.pid == os.getpid() for item in wa.list_targets())
        foreground = wa.frontmost_target()
        if foreground is not None:
            assert isinstance(foreground, wa.Target)
            assert wa.validate_target(foreground) is True

        windows = wa.target_windows(target)
        window = next(item for item in windows if item["hwnd"] == fixture.hwnd)
        region = [window["x"], window["y"], window["w"], window["h"]]
        size = [window["w"], window["h"]]

        accessibility = wa.Accessibility()
        elements = accessibility.elements(target, region, size)
        serialized = json.dumps(elements, ensure_ascii=False)
        assert "hunter2" not in serialized
        assert fixture.password_text() == "hunter2"

        validator = jsonschema.Draft202012Validator(AX_ELEMENT_SCHEMA)
        for element in elements:
            validator.validate(element)

        apply_button = next(
            element
            for element in elements
            if element["role"] == "AXButton" and element["title"] == "Apply"
        )
        name_edit = next(
            element
            for element in elements
            if element["role"] == "AXTextField" and element["id"] == "102"
        )
        assert apply_button["id"] == "101"
        assert name_edit["value"] == "Jev"

        result = accessibility.act(target, apply_button, "el_press")
        assert result == {"ok": True, "via": "ax-press"}
        assert fixture.wait_for_clicks(1)

        result = accessibility.act(target, name_edit, "el_type", "2")
        assert result == {"ok": True, "via": "ax-value"}
        assert fixture.edit_text() == "Jev2"

        before = fixture.clicks
        center_x = apply_button["x"] + apply_button["w"] // 2
        center_y = apply_button["y"] + apply_button["h"] // 2
        result = accessibility.background(
            target,
            {"verb": "click", "args": {"x": center_x, "y": center_y}},
            region,
            size,
        )
        assert result == {"ok": True, "via": "ax-press"}
        assert fixture.wait_for_clicks(before + 1)

        refreshed = accessibility.elements(target, region, size)
        name_edit = next(
            element
            for element in refreshed
            if element["role"] == "AXTextField" and element["id"] == "102"
        )
        result = accessibility.background(
            target,
            {
                "verb": "el_type",
                "args": {"element": name_edit, "text": "3"},
            },
            region,
            size,
        )
        assert result == {"ok": True, "via": "ax-value"}
        assert fixture.edit_text() == "Jev23"

        result = accessibility.background(
            target,
            {"verb": "el_focus", "args": {"element": name_edit}},
            region,
            size,
        )
        assert result["ok"] is False
        assert result["error"].startswith("background_unsupported")
    finally:
        fixture_hwnd = fixture.hwnd
        fixture.stop()

    remaining = [
        item
        for item in wa.target_windows(
            wa.Target(os.getpid(), target.start_time, target.name)
        )
        if item["hwnd"] == fixture_hwnd
    ]
    assert remaining == []
