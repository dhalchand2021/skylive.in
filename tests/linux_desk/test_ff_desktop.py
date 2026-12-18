#!/usr/bin/env python3
"""ff_desktop: window control (FreeFall Windows extension) + keyboard input (ydotool) on GNOME Wayland."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "clients/linux-desk"))
import ff_desktop as D  # noqa: E402

WINS = [
    {
        "id": "11",
        "user_time": 300,
        "title": "notes.txt - Text Editor",
        "wm_class": "org.gnome.TextEditor",
        "app_id": "org.gnome.TextEditor.desktop",
        "app_name": "Text Editor",
        "pid": 500,
        "focus": False,
        "minimized": False,
    },
    {
        "id": "12",
        "user_time": 200,
        "title": "Terminal",
        "wm_class": "org.gnome.Ptyxis",
        "app_id": "org.gnome.Ptyxis.desktop",
        "app_name": "Terminal",
        "pid": 501,
        "focus": False,
        "minimized": False,
    },
    {
        "id": "13",
        "user_time": 400,
        "title": "FreeFall Assistant",
        "wm_class": "com.freefall.assistant",
        "app_id": "freefall-assistant.desktop",
        "app_name": "FreeFall Assistant",
        "pid": 502,
        "focus": True,
        "minimized": False,
    },
    {
        "id": "14",
        "user_time": 100,
        "title": "YouTube - Google Chrome",
        "wm_class": "Google-chrome",
        "app_id": "google-chrome.desktop",
        "app_name": "Google Chrome",
        "pid": 503,
        "focus": False,
        "minimized": False,
    },
]


class FakeBus:
    """Stands in for the extension: Activate moves focus, Close removes the window."""

    def __init__(self, wins=None, up=True, focus_follows=True):
        self.wins = [dict(w) for w in (wins if wins is not None else WINS)]
        self.up = up
        self.focus_follows = focus_follows
        self.calls = []

    def __call__(self, method, *args):
        self.calls.append((method, args))
        if not self.up:
            raise D.DesktopError("org.freefall.Windows is not on the session bus")
        if method == "Version":
            return 1
        if method == "List":
            return list(self.wins)
        target = next((w for w in self.wins if w["id"] == str(args[0])), None)
        if target is None:
            return False
        if method == "Activate" and self.focus_follows:
            for w in self.wins:
                w["focus"] = w is target
        if method == "Close":
            self.wins.remove(target)
        return True


class FakeYdo:
    def __init__(self):
        self.typed, self.keys = [], []

    def type_text(self, text):
        self.typed.append(text)

    def keycodes(self, codes):
        self.keys.append(list(codes))


def desk(**kw):
    ydo = FakeYdo()
    return D.Desktop(call=FakeBus(**kw), ydotool=ydo, sleep=lambda _s: None), ydo


class KeySpec(unittest.TestCase):
    def test_ctrl_s(self):
        self.assertEqual([29, 31], D.parse_combo("ctrl+s"))

    def test_aliases_and_case(self):
        self.assertEqual([28], D.parse_combo("Enter"))
        self.assertEqual([28], D.parse_combo("return"))
        self.assertEqual([29, 42, 20], D.parse_combo("Control+Shift+T"))
        self.assertEqual([125], D.parse_combo("super"))

    def test_sequence(self):
        self.assertEqual([[29, 30], [14]], D.parse_keys("ctrl+a, backspace"))

    def test_events_press_then_release_reversed(self):
        self.assertEqual(["29:1", "31:1", "31:0", "29:0"], D.combo_events([29, 31]))

    def test_unknown_key_refused(self):
        with self.assertRaises(D.DesktopError):
            D.parse_combo("ctrl+banana")

    def test_dangerous_combos_refused(self):
        for spec in ("ctrl+alt+delete", "ctrl+alt+backspace", "super+l"):
            with self.assertRaises(D.DesktopError, msg=spec):
                D.parse_keys(spec)


class Windows(unittest.TestCase):
    def test_unavailable_is_reported_not_raised(self):
        d, _ = desk(up=False)
        self.assertFalse(d.available())

    def test_find_by_spoken_name(self):
        d, _ = desk()
        self.assertEqual("11", d.find("text editor")[0]["id"])
        self.assertEqual("14", d.find("chrome")[0]["id"])
        self.assertEqual("14", d.find("youtube")[0]["id"])

    def test_find_never_returns_the_assistant(self):
        d, _ = desk()
        self.assertEqual([], d.find("freefall assistant"))

    def test_last_used_window_skips_assistant(self):
        d, _ = desk()
        self.assertEqual("11", d.last_used()["id"])

    def test_focus_is_verified(self):
        d, _ = desk(focus_follows=False)
        with self.assertRaises(D.DesktopError):
            d.focus(d.find("text editor")[0])

    def test_focus_ok(self):
        d, _ = desk()
        self.assertEqual("11", d.focus(d.find("text editor")[0])["id"])


class Input(unittest.TestCase):
    def test_type_into_named_window(self):
        d, ydo = desk()
        out = d.type_into("text editor", "hello -- world", enter=True)
        self.assertEqual("Text Editor", out["app"])
        self.assertEqual(["hello -- world"], ydo.typed)
        self.assertEqual([["28:1", "28:0"]], ydo.keys)

    def test_terminal_refused(self):
        d, ydo = desk()
        with self.assertRaises(D.DesktopError):
            d.type_into("terminal", "rm -rf ~")
        with self.assertRaises(D.DesktopError):
            d.keys_into("terminal", "enter")
        self.assertEqual([], ydo.typed)

    def test_no_window_no_typing(self):
        d, ydo = desk()
        with self.assertRaises(D.DesktopError):
            d.type_into("spotify", "hi")
        self.assertEqual([], ydo.typed)

    def test_extension_down_no_typing(self):
        d, ydo = desk(up=False)
        with self.assertRaises(D.DesktopError):
            d.type_into("text editor", "hi")
        self.assertEqual([], ydo.typed)

    def test_non_ascii_refused(self):
        d, ydo = desk()
        with self.assertRaises(D.DesktopError):
            d.type_into("text editor", "caf\u00e9")
        self.assertEqual([], ydo.typed)

    def test_keys_into_default_last_used(self):
        d, ydo = desk()
        out = d.keys_into(None, "ctrl+s")
        self.assertEqual("Text Editor", out["app"])
        self.assertEqual([["29:1", "31:1", "31:0", "29:0"]], ydo.keys)

    def test_close_window_gracefully(self):
        d, _ = desk()
        closed = d.close_app("chrome")
        self.assertEqual(["14"], closed)


class FriendlyErrorTests(unittest.TestCase):
    def test_extension_not_loaded_errors_say_relogin(self):
        for raw in (
            'GDBus.Error:org.freedesktop.DBus.Error.NameHasNoOwner: Name "org.freefall.Windows" does not exist',
            "GDBus.Error:org.freedesktop.DBus.Error.ServiceUnknown: The name org.freefall.Windows was not provided",
            "GDBus.Error:org.freedesktop.DBus.Error.UnknownMethod: No such method \u201cScreenshot\u201d",
        ):
            self.assertIn("log out and back in", D.friendly_bus_error(raw), raw)
        self.assertIn("boom", D.friendly_bus_error("GDBus.Error:x.y: boom"))


class ExtensionKeyboardTests(unittest.TestCase):
    """ydotool types through uinput into whatever REAL window has focus; on FreeFall's desktop that would be the user's."""

    def desk_v3(self):
        bus = FakeBus()

        def call(method, *args):
            if method in ("TypeText", "Keys"):
                bus.calls.append((method, args))
                return True
            return 3 if method == "Version" else bus(method, *args)

        ydo = FakeYdo()
        return D.Desktop(call=call, ydotool=ydo, sleep=lambda _s: None), ydo, bus

    def test_v3_types_and_presses_through_the_extension(self):
        d, ydo, bus = self.desk_v3()
        d.type_into(None, "hi", enter=True)
        d.keys_into(None, "ctrl+s")
        self.assertEqual(([], []), (ydo.typed, ydo.keys))
        sent = [c for c in bus.calls if c[0] in ("TypeText", "Keys")]
        self.assertEqual([("TypeText", ("hi",)), ("Keys", ([0xFF0D],)), ("Keys", ([0xFFE3, ord("s")],))], sent)


if __name__ == "__main__":
    unittest.main()
