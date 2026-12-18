#!/usr/bin/env python3
"""Unit tests for the FreeFall assistant action layer (no model, no launches).

Run: python3 -I /opt/freefall/app/tests/test_assistant_actions.py
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from xml.etree import ElementTree
from unittest import mock
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "clients/linux-desk" / "freefall-assistant.py"
spec = importlib.util.spec_from_file_location("ffa", APP)
ffa = importlib.util.module_from_spec(spec)
sys.modules["ffa"] = ffa
assert spec.loader is not None
spec.loader.exec_module(ffa)


class FakeApp:
    def __init__(self, app_id, name, generic="", keywords=(), exe="", show=True):
        self.app_id, self.name, self.generic = app_id, name, generic
        self.keywords, self.exe, self.show = list(keywords), exe, show


INDEX = [
    ffa.AppEntry("Timberborn.desktop", "Timberborn", "", [], "steam", True, ""),
    ffa.AppEntry("steam.desktop", "Install Steam", "", ["games", "installer", "valve"], "steam-igpu", True, ""),
    ffa.AppEntry("firefox_firefox.desktop", "Firefox", "Web Browser", ["internet", "web"], "firefox", True, ""),
    ffa.AppEntry("org.gnome.Nautilus.desktop", "Files", "", ["folder", "manager", "explore"], "nautilus", True, ""),
    ffa.AppEntry("org.gnome.Settings.desktop", "Settings", "", ["preferences"], "gnome-control-center", True, ""),
    ffa.AppEntry("org.gnome.Ptyxis.desktop", "Terminal", "", ["command", "shell", "prompt"], "ptyxis", True, ""),
    ffa.AppEntry(
        "org.gnome.TextEditor.desktop",
        "Text Editor",
        "",
        ["text", "editor", "plaintext"],
        "gnome-text-editor",
        True,
        "",
    ),
    ffa.AppEntry("blender.desktop", "Blender", "3D modeller", ["3d"], "blender", True, ""),
]


class ResolveTests(unittest.TestCase):
    def check(self, query, want):
        hits = ffa.resolve_app(query, INDEX)
        self.assertTrue(hits, f"{query!r} resolved to nothing")
        self.assertEqual(hits[0].app_id, want, f"{query!r} -> {[h.app_id for h in hits]}")

    def test_required_names(self):
        self.check("steam", "steam.desktop")
        self.check("Steam", "steam.desktop")
        self.check("firefox", "firefox_firefox.desktop")
        self.check("the browser", "firefox_firefox.desktop")
        self.check("files", "org.gnome.Nautilus.desktop")
        self.check("file manager", "org.gnome.Nautilus.desktop")
        self.check("settings", "org.gnome.Settings.desktop")
        self.check("terminal", "org.gnome.Ptyxis.desktop")
        self.check("text editor", "org.gnome.TextEditor.desktop")
        self.check("blendr", "blender.desktop")

    def test_no_match_gives_nothing(self):
        self.assertEqual(ffa.resolve_app("photoshop", INDEX), [])


class DisplayNameTests(unittest.TestCase):
    def test_installer_named_entry(self):
        self.assertEqual(ffa.display_name("Install Steam", "steam.desktop"), "Steam")
        self.assertEqual(ffa.display_name("Install Wizard", "wizard-setup.desktop"), "Install Wizard")
        self.assertEqual(ffa.display_name("Files", "org.gnome.Nautilus.desktop"), "Files")


class ProcessNameTests(unittest.TestCase):
    def test_names(self):
        steam = ffa.AppEntry("steam.desktop", "Install Steam", "", [], "steam-igpu", True, "", "steam-igpu %U")
        self.assertIn("steam", ffa.process_names(steam))
        game = ffa.AppEntry(
            "Timberborn.desktop", "Timberborn", "", [], "steam", True, "", "steam steam://rungameid/1062090"
        )
        self.assertEqual(ffa.process_names(game), set())
        editor = ffa.AppEntry(
            "org.gnome.TextEditor.desktop", "Text Editor", "", [], "gnome-text-editor", True, "", "gnome-text-editor %U"
        )
        self.assertIn("gnome-text-edit", ffa.process_names(editor))  # comm is 15 chars


class SessionEnvTests(unittest.TestCase):
    def test_derives_x11_from_xwayland(self):
        with tempfile.TemporaryDirectory() as root:
            proc = Path(root) / "4242"
            proc.mkdir()
            (proc / "cmdline").write_bytes(
                b"/usr/bin/Xwayland\0:0\0-rootless\0-auth\0/run/user/%d/.mutter-Xwaylandauth.AB12\0" % os.getuid()
            )
            (proc / "comm").write_text("Xwayland\n")
            env = ffa.session_env({"PATH": "/usr/bin", "XDG_RUNTIME_DIR": "/run/user/1000"}, proc_root=root)
        self.assertEqual(env["DISPLAY"], ":0")
        self.assertTrue(env["XAUTHORITY"].endswith(".mutter-Xwaylandauth.AB12"))
        self.assertIn("DBUS_SESSION_BUS_ADDRESS", env)
        self.assertIn("XDG_RUNTIME_DIR", env)

    def test_spawn_uses_session_env(self):
        seen = {}
        real = ffa.subprocess.run

        def fake_run(argv, **kw):
            seen.update(kw.get("env") or {})
            return real(["true"])

        ffa.subprocess.run = fake_run
        self.addCleanup(setattr, ffa.subprocess, "run", real)
        ffa.spawn_detached(["gtk-launch", "x"])
        self.assertIn("DISPLAY", seen)


class PathTests(unittest.TestCase):
    def test_local_bin_on_path(self):
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / ".local" / "bin").mkdir(parents=True)
            old = dict(os.environ)
            try:
                os.environ["HOME"] = home
                os.environ["PATH"] = "/usr/bin:/bin"
                ffa.widen_data_dirs()
                self.assertIn(f"{home}/.local/bin", os.environ["PATH"].split(":"))
            finally:
                os.environ.clear()
                os.environ.update(old)


class VolumeTests(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(ffa.volume_args("30"), ["set-volume", "@DEFAULT_AUDIO_SINK@", "0.30"])
        self.assertEqual(ffa.volume_args("30%"), ["set-volume", "@DEFAULT_AUDIO_SINK@", "0.30"])
        self.assertEqual(ffa.volume_args("up")[:3], ["set-volume", "-l", "1.0"])
        self.assertEqual(ffa.volume_args("mute"), ["set-mute", "@DEFAULT_AUDIO_SINK@", "1"])
        self.assertEqual(ffa.volume_args("unmute"), ["set-mute", "@DEFAULT_AUDIO_SINK@", "0"])
        with self.assertRaises(ValueError):
            ffa.volume_args("250")


class SafetyTests(unittest.TestCase):
    def test_affirmative(self):
        for yes in ("yes", "Yes.", "yeah do it", "yep", "confirm"):
            self.assertTrue(ffa.is_affirmative(yes), yes)
        for no in ("no", "open steam", "yes? no wait", ""):
            self.assertFalse(ffa.is_affirmative(no), no)

    def test_close_needs_confirmation(self):
        real = ffa.processes_for
        ffa.processes_for = lambda app: [2**22 + 7]  # pretend running; never signalled
        self.addCleanup(setattr, ffa, "processes_for", real)
        out = ffa.dispatch_tool(
            "close_app", {"name": "steam", "confirm": True}, {"user_text": "open my mail", "index": INDEX}
        )
        self.assertFalse(out["ok"])
        self.assertTrue(out.get("needs_confirmation"))

    def test_no_shell_or_delete_tools(self):
        names = {t["function"]["name"] for t in ffa.TOOLS}
        for want in (
            "open_app",
            "open_url",
            "web_search",
            "open_path",
            "set_volume",
            "media",
            "list_running_apps",
            "close_app",
            "focus_app",
            "computer",
        ):
            self.assertIn(want, names)
        for bad in ("shell", "run_command", "delete_file", "shutdown"):
            self.assertNotIn(bad, names)

    def test_unknown_tool(self):
        out = ffa.dispatch_tool("rm_rf", {}, {"user_text": "", "index": INDEX})
        self.assertFalse(out["ok"])

    def test_open_url_named_browser(self):
        seen = []
        real = ffa.spawn_detached
        ffa.spawn_detached = lambda argv, timeout=15: (seen.append(argv), (True, ""))[1]
        self.addCleanup(setattr, ffa, "spawn_detached", real)
        out = ffa.dispatch_tool(
            "open_url", {"url": "example.com", "browser": "firefox"}, {"user_text": "", "index": INDEX}
        )
        self.assertTrue(out["ok"], out)
        self.assertEqual(seen[-1], ["gtk-launch", "firefox_firefox.desktop", "https://example.com"])
        self.assertEqual(out["opened_with"], "Firefox")
        out = ffa.dispatch_tool("open_url", {"url": "example.com"}, {"user_text": "", "index": INDEX})
        self.assertEqual(out["opened_with"], "default browser")

    def test_url_scheme_guard(self):
        out = ffa.dispatch_tool("open_url", {"url": "file:///etc/passwd"}, {"user_text": "", "index": INDEX})
        self.assertFalse(out["ok"])

    def fake(self, tmp, rc=0, ok=True):
        fake = Path(tmp) / "freefall-do"
        fake.write_text(
            "#!/usr/bin/env python3\nimport json,sys\n"
            f"print(json.dumps({{'ok': {ok}, 'summary': 'typed hi', 'status': 'done' if {ok} else 'max_turns', 'argv': sys.argv[1:]}}))\n"
            f"sys.exit({rc})\n"
        )
        fake.chmod(0o755)
        return str(fake)


class AdversarialTests(unittest.TestCase):
    """the model must not turn run_freefall/close_app into a shell or a silent kill."""

    def fake(self, tmp):
        return SafetyTests.fake(self, tmp)

    def test_close_needs_a_prior_ask(self):
        real = ffa.processes_for
        killed = []
        ffa.processes_for = lambda app: [2**22 + 7]
        real_kill = ffa.os.kill
        ffa.os.kill = lambda pid, sig: killed.append(pid)
        self.addCleanup(setattr, ffa, "processes_for", real)
        self.addCleanup(setattr, ffa.os, "kill", real_kill)
        ffa.PENDING_CLOSE.clear()
        # "yes" answering some other question must not close an app nobody asked about
        out = ffa.dispatch_tool(
            "close_app", {"name": "steam", "confirm": True}, {"user_text": "yes", "index": INDEX, "gate": None}
        )
        self.assertFalse(out["ok"], out)
        self.assertEqual(killed, [])
        # the asked-for flow: ask, then yes
        out = ffa.dispatch_tool(
            "close_app", {"name": "steam"}, {"user_text": "steam is slow", "index": INDEX, "gate": None}
        )
        self.assertTrue(out.get("needs_confirmation"))
        out = ffa.dispatch_tool(
            "close_app", {"name": "firefox", "confirm": True}, {"user_text": "yes", "index": INDEX, "gate": None}
        )
        self.assertFalse(out["ok"], "yes for steam must not close firefox")
        out = ffa.dispatch_tool(
            "close_app", {"name": "steam", "confirm": True}, {"user_text": "yes", "index": INDEX, "gate": None}
        )
        self.assertTrue(out["ok"], out)
        self.assertEqual(killed, [2**22 + 7])


class LoopTests(unittest.TestCase):
    def test_loop_executes_tool_and_reports(self):
        calls = []

        def fake_chat(cfg, messages, tools, tool_choice):
            calls.append(tool_choice)
            if len(calls) == 1:
                return {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "set_volume", "arguments": json.dumps({"level": "30"})},
                        }
                    ],
                }
            return {"role": "assistant", "content": "Volume is at 30 percent."}

        ran = []

        def fake_dispatch(name, args, ctx):
            ran.append((name, args))
            return {"ok": True, "volume": "0.30"}

        result = ffa.run_turn(
            {"system_prompt": "x", "max_steps": 6},
            [],
            "set volume to 30",
            chat=fake_chat,
            dispatch=fake_dispatch,
            ctx={},
        )
        self.assertEqual(ran, [("set_volume", {"level": "30"})])
        self.assertEqual(result["reply"], "Volume is at 30 percent.")
        self.assertEqual(result["tools"][0]["ok"], True)

    def test_loop_step_cap(self):
        def always_tool(cfg, messages, tools, tool_choice):
            if tool_choice == "none":
                return {"role": "assistant", "content": "I stopped."}
            return {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {"id": "c", "type": "function", "function": {"name": "list_running_apps", "arguments": "{}"}}
                ],
            }

        result = ffa.run_turn(
            {"system_prompt": "x", "max_steps": 3},
            [],
            "loop",
            chat=always_tool,
            dispatch=lambda n, a, c: {"ok": True},
            ctx={},
        )
        self.assertEqual(len(result["tools"]), 3)
        self.assertEqual(result["reply"], "I stopped.")


# ---- real window control + keyboard + honesty -----------------------------------

sys.path.insert(0, str(APP.parent))
import ff_desktop  # noqa: E402
import ff_gate  # noqa: E402

DESK_WINS = [
    {
        "id": "11",
        "title": "notes.txt - Text Editor",
        "wm_class": "org.gnome.TextEditor",
        "app_id": "org.gnome.TextEditor.desktop",
        "app_name": "Text Editor",
        "pid": 500,
        "focus": False,
        "minimized": False,
        "user_time": 300,
    },
    {
        "id": "13",
        "title": "FreeFall Assistant",
        "wm_class": "com.freefall.assistant",
        "app_id": "freefall-assistant.desktop",
        "app_name": "FreeFall Assistant",
        "pid": 502,
        "focus": True,
        "minimized": False,
        "user_time": 400,
    },
]


class FakeDesk(ff_desktop.Desktop):
    def __init__(self, up=True):
        self.typed, self.closed = [], []
        self.stays, self.gone = set(), set()  # windows that ask to save first / that closed
        wins = [dict(w) for w in DESK_WINS]

        def call(method, *args):
            if not up:
                raise ff_desktop.DesktopError("window control is not active yet (log out and back in once)")
            if method == "Version":
                return 1
            if method == "List":
                return [w for w in wins if w["id"] not in self.gone or w["id"] in self.stays]
            for w in wins:
                if method == "Activate":
                    w["focus"] = w["id"] == str(args[0])
            if method == "Close":
                self.closed.append(str(args[0]))
                self.gone.add(str(args[0]))
            return True

        outer = self

        class Y:
            def type_text(self, text):
                outer.typed.append(text)

            def keycodes(self, codes):
                outer.typed.append(tuple(codes))

        super().__init__(call=call, ydotool=Y(), sleep=lambda _s: None)


class DesktopToolTests(unittest.TestCase):
    def ctx(self, up=True, text="x", gate=None):
        return {"index": INDEX, "user_text": text, "desktop": FakeDesk(up), "gate": gate}

    def test_new_tools_are_offered(self):
        names = {t["function"]["name"] for t in ffa.TOOLS}
        self.assertTrue({"list_windows", "type_text", "press_keys"} <= names, names)

    def test_type_text_goes_to_named_window(self):
        c = self.ctx()
        out = ffa.dispatch_tool("type_text", {"text": "hello", "app": "text editor"}, c)
        self.assertTrue(out["ok"], out)
        self.assertEqual(c["desktop"].typed, ["hello"])

    def test_type_text_without_extension_is_honest(self):
        c = self.ctx(up=False)
        out = ffa.dispatch_tool("type_text", {"text": "hello", "app": "text editor"}, c)
        self.assertFalse(out["ok"])
        self.assertIn("log out", out["error"])
        self.assertEqual(c["desktop"].typed, [])

    def test_press_keys(self):
        c = self.ctx()
        out = ffa.dispatch_tool("press_keys", {"keys": "ctrl+s", "app": "text editor"}, c)
        self.assertTrue(out["ok"], out)

    def test_list_windows_uses_extension(self):
        out = ffa.dispatch_tool("list_windows", {}, self.ctx())
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["windows"], [{"app": "Text Editor", "title": "notes.txt - Text Editor"}])

    def test_asked_to_close_means_close(self):
        """Who asks to close something is not asked again."""
        for text in ("close the text editor", "clear all open windows that aren't in active use", "quit the editor"):
            c = self.ctx(text=text)
            out = ffa.dispatch_tool("close_app", {"name": "text editor"}, c)
            self.assertTrue(out["ok"], out)
            self.assertEqual(c["desktop"].closed, ["11"])

    def test_the_model_cannot_close_on_its_own_idea(self):
        c = self.ctx(text="open firefox")
        self.assertTrue(
            ffa.dispatch_tool("close_app", {"name": "text editor", "confirm": True}, c).get("needs_confirmation")
        )
        self.assertEqual(c["desktop"].closed, [])

    def test_close_everything_in_one_call(self):
        c = self.ctx(text="close everything")
        out = ffa.dispatch_tool("close_app", {"name": "all"}, c)
        self.assertTrue(out["ok"], out)
        self.assertEqual(
            sorted(c["desktop"].closed), sorted(w["id"] for w in DESK_WINS if not ff_desktop.is_assistant(w))
        )

    def test_with_the_gate_closing_asks_once_for_all_windows(self):
        for yes in (False, True):
            gate = mock.Mock(**{"confirm.return_value": yes})
            c = self.ctx(text="close everything", gate=gate)
            out = ffa.dispatch_tool("close_app", {"name": "all"}, c)
            self.assertEqual((gate.confirm.call_count, out["ok"], bool(c["desktop"].closed)), (1, yes, yes), out)

    def test_with_the_gate_ending_an_app_without_a_window_asks_too(self):
        for yes in (False, True):
            gate = mock.Mock(**{"confirm.return_value": yes})
            c = self.ctx(up=False, text="close the text editor", gate=gate)
            with (
                mock.patch.object(ffa, "processes_for", return_value=[4242]),
                mock.patch.object(ffa.os, "kill") as kill,
            ):
                out = ffa.dispatch_tool("close_app", {"name": "text editor"}, c)
            self.assertEqual((gate.confirm.call_count, kill.call_count, out["ok"]), (1, int(yes), yes), out)

    def test_the_gate_stops_typing_and_keys_before_they_happen(self):
        for error in (ff_gate.Denied("dangerous"), ff_gate.Declined("Press ctrl+w?")):
            gate = mock.Mock(**{"check.side_effect": error})
            for tool, args in (("type_text", {"text": "x", "press_enter": True}), ("press_keys", {"keys": "ctrl+w"})):
                c = self.ctx(gate=gate)
                out = ffa.dispatch_tool(tool, {**args, "app": "text editor"}, c)
                self.assertFalse(out["ok"], out)
                self.assertEqual(c["desktop"].typed, [])

    def test_without_the_gate_package_nothing_is_touched(self):
        c = self.ctx()
        del c["gate"]
        with mock.patch.object(ff_gate, "load", side_effect=ff_gate.GateMissing("the safety gate is not installed")):
            out = ffa.dispatch_tool("type_text", {"text": "hello", "app": "text editor"}, c)
        self.assertIn("safety gate", out["error"])
        self.assertEqual(c["desktop"].typed, [])

    def test_unsaved_work_is_saved_not_lost_and_not_claimed(self):
        saved = []
        c = self.ctx(text="close the text editor")
        c["desktop"].stays = {"11"}

        def computer(args, ctx):
            saved.append(args["task"])
            c["desktop"].stays.clear()
            return {"ok": True}

        with mock.patch.object(ffa, "tool_computer", computer):
            out = ffa.dispatch_tool("close_app", {"name": "text editor"}, c)
        self.assertTrue(out["ok"], out)
        self.assertEqual(len(saved), 1)
        self.assertIn("save", saved[0].lower())
        c["desktop"].stays, c["desktop"].gone = {"11"}, set()
        with mock.patch.object(ffa, "tool_computer", lambda a, x: {"ok": False}):
            out = ffa.dispatch_tool("close_app", {"name": "text editor"}, c)
        self.assertFalse(out["ok"])
        self.assertIn("still open", out["error"])


class HonestyTests(unittest.TestCase):
    def test_nothing_is_closed_or_opened_by_words(self):
        """Seen live: "All four are closed." after no tool call at all."""
        for lie in (
            "All four are closed. The paint window is the only one left.",
            "I closed them.",
            "I opened Firefox for you.",
            "Deleted.",
            "I sent the email.",
            "It is now installed.",
        ):
            self.assertNotEqual(lie, ffa.check_claims(lie, []), lie)
        for fine in ("Chrome is open and the editor too.", "What should be closed?", "Nothing is open right now."):
            self.assertEqual(fine, ffa.check_claims(fine, []), fine)

    def test_a_false_claim_gets_one_chance_to_really_do_it(self):
        calls = []

        def chat(cfg, messages, tools, tool_choice):
            calls.append(messages[-1])
            if len(calls) == 1:
                return {"content": "All closed."}
            if len(calls) == 2:
                return {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "c",
                            "type": "function",
                            "function": {"name": "close_app", "arguments": '{"name": "all"}'},
                        }
                    ],
                }
            return {"content": "All closed."}

        out = ffa.run_turn(
            {"system_prompt": "x", "max_steps": 3},
            [],
            "figure it out yourself",
            chat=chat,
            dispatch=lambda n, a, c: {"ok": True},
            ctx={},
        )
        self.assertEqual([t["name"] for t in out["tools"]], ["close_app"])
        self.assertEqual(out["reply"], "All closed.")
        self.assertIn("no tool", calls[1]["content"])

    def test_a_no_ends_the_turn_in_plain_words(self):
        """Seen live: "I only got part of that done: close_app failed. Ask me again" after the person said no."""
        calls = []

        def chat(cfg, messages, tools, tool_choice):
            calls.append(messages[-1])
            return {
                "content": None,
                "tool_calls": [
                    {"id": "c", "type": "function", "function": {"name": "close_app", "arguments": '{"name": "all"}'}}
                ],
            }

        no = {"ok": False, "needs_confirmation": True, "declined": "Close Calculator"}
        out = ffa.run_turn(
            {"system_prompt": "x", "max_steps": 3},
            [],
            "close everything",
            chat=chat,
            dispatch=lambda n, a, c: no,
            ctx={},
        )
        self.assertEqual(out["reply"], "I left that alone, because I got no yes: Close Calculator.")
        self.assertEqual(len(calls), 1)

    def test_false_success_claim_is_corrected(self):
        def chat(cfg, messages, tools, tool_choice):
            if tool_choice == "auto" and not any(m.get("role") == "tool" for m in messages):
                return {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "c",
                            "type": "function",
                            "function": {"name": "open_app", "arguments": '{"name": "spotify"}'},
                        }
                    ],
                }
            return {"content": "Spotify is open."}

        result = ffa.run_turn(
            {"system_prompt": "x", "max_steps": 3},
            [],
            "open spotify",
            chat=chat,
            dispatch=lambda n, a, c: {"ok": False, "error": "no installed app matches 'spotify'"},
            ctx={},
        )
        self.assertIn("did not work", result["reply"])
        self.assertIn("spotify", result["reply"].lower())

    def test_honest_failure_reply_untouched(self):
        def chat(cfg, messages, tools, tool_choice):
            if not any(m.get("role") == "tool" for m in messages):
                return {
                    "content": None,
                    "tool_calls": [
                        {"id": "c", "type": "function", "function": {"name": "open_app", "arguments": "{}"}}
                    ],
                }
            return {"content": "I couldn't find Spotify."}

        result = ffa.run_turn(
            {"system_prompt": "x", "max_steps": 3},
            [],
            "open spotify",
            chat=chat,
            dispatch=lambda n, a, c: {"ok": False, "error": "nope"},
            ctx={},
        )
        self.assertEqual("I couldn't find Spotify.", result["reply"])


class LaunchProofTests(unittest.TestCase):
    def test_slow_launcher_without_process_is_not_claimed(self):
        orig = (ffa.spawn_detached, ffa.processes_for, ffa.time.sleep)
        try:
            ffa.spawn_detached = lambda argv, timeout=15: (True, "launcher still running (treated as started)")
            ffa.processes_for = lambda app: []
            ffa.time.sleep = lambda s: None
            out = ffa.dispatch_tool("open_app", {"name": "blender"}, {"index": INDEX})
        finally:
            ffa.spawn_detached, ffa.processes_for, ffa.time.sleep = orig
        self.assertFalse(out.get("verified"), out)
        self.assertIn("not confirmed", out.get("note", ""))


class RoundTwoTests(unittest.TestCase):
    def test_generic_runtime_is_not_an_app_process(self):
        app = ffa.AppEntry(
            "med.desktop",
            "Medication Import",
            "",
            [],
            "node",
            True,
            "/usr/bin/node /srv/projects/med/node_modules/electron/cli.js main.js",
        )
        self.assertNotIn("node", ffa.process_names(app))

    def test_empty_reply_after_tools_is_never_empty(self):
        def chat(cfg, messages, tools, tool_choice):
            if tool_choice == "none":
                return {"content": ""}
            return {
                "content": None,
                "tool_calls": [{"id": "c", "type": "function", "function": {"name": "type_text", "arguments": "{}"}}],
            }

        result = ffa.run_turn(
            {"system_prompt": "x", "max_steps": 2},
            [],
            "type hi",
            chat=chat,
            dispatch=lambda n, a, c, _seen=[]: (
                (_seen.append(1) or {"ok": True})
                if not _seen
                else {"ok": False, "error": "window control is not active yet"}
            ),
            ctx={},
        )
        self.assertTrue(result["reply"].strip(), result)
        self.assertIn("window control is not active yet", result["reply"])


class InputLineTests(unittest.TestCase):
    """the text cursor stayed at the start of the line while the user typed."""

    def line(self, text, cursor, key, char="", sel=None):
        return ffa.edit_line(text, cursor, key, char, sel)

    def test_cursor_follows_typing(self):
        text, cur = "", 0
        for ch in "the curs":
            text, cur = self.line(text, cur, "", ch)
        self.assertEqual((text, cur), ("the curs", 8))

    def test_editing_keys(self):
        self.assertEqual(self.line("abc", 2, "BackSpace"), ("ac", 1))
        self.assertEqual(self.line("abc", 0, "BackSpace"), ("abc", 0))
        self.assertEqual(self.line("abc", 1, "Delete"), ("ac", 1))
        self.assertEqual(self.line("abc", 3, "Delete"), ("abc", 3))
        self.assertEqual(self.line("abc", 1, "Left"), ("abc", 0))
        self.assertEqual(self.line("abc", 3, "Right"), ("abc", 3))
        self.assertEqual(self.line("abc", 1, "Home"), ("abc", 0))
        self.assertEqual(self.line("abc", 1, "End"), ("abc", 3))

    def test_selection_is_replaced(self):
        self.assertEqual(self.line("hello you", 9, "", "X", (6, 9)), ("hello X", 7))
        self.assertEqual(self.line("hello you", 9, "BackSpace", "", (5, 9)), ("hello", 5))
        self.assertEqual(self.line("hello", 5, "Left", "", (1, 4)), ("hello", 1))

    def test_paste_is_one_line(self):
        self.assertEqual(self.line("ab", 1, "", "x\ny\t"), ("ax yb", 4))

    def test_unknown_key_is_not_ours(self):
        self.assertIsNone(self.line("ab", 1, "F5"))

    def test_the_field_shows_the_cursor_and_wraps(self):
        """one line, longer text wraps the last word to the next line; stays small."""
        src = APP.read_text()
        body = src[src.index("def render_line()") : src.index("def type_entry_key")]
        self.assertIn('place_cursor(text.get_iter_at_offset(line["cursor"]))', body)
        self.assertIn("set_min_content_height(height)", body)
        self.assertIn("scroll_mark_onscreen", body)
        build = src[src.index("entry = Gtk.TextView(") : src.index("send_button = icon_button(")]
        self.assertIn("Gtk.WrapMode.WORD_CHAR", build)
        self.assertEqual(ffa.INPUT_LINES, 3)

    def test_a_grown_field_shows_every_line(self):
        """(field height, whether it must scroll) from the bottom of the text and the height of a line."""
        self.assertEqual(ffa.field_size(16, 16), (17, False))
        self.assertEqual(ffa.field_size(49, 16), (50, False))  # a line is really 16.5 px: three lines still fit
        self.assertEqual(ffa.field_size(66, 16), (51, True))


class LauncherTests(unittest.TestCase):
    """The dock shows the app's own icon only when the launcher names the window's app id."""

    ROOT = APP.parent
    ENTRY = (ROOT / "share/applications/freefall-assistant.desktop").read_text().splitlines()

    def test_the_window_belongs_to_the_launcher(self):
        self.assertIn(f"StartupWMClass={ffa.APP_ID}", self.ENTRY)

    def test_the_icon_exists_and_is_the_projects_mark(self):
        self.assertIn("Icon=freefall-assistant", self.ENTRY)
        svg = (self.ROOT / "share/icons/hicolor/scalable/apps/freefall-assistant.svg").read_text()
        ElementTree.fromstring(svg)
        self.assertIn("#FF6233", svg)

    def test_a_new_icon_replaces_the_cached_one(self):
        self.assertIn("gtk-update-icon-cache", (self.ROOT / "install-assistant.sh").read_text())


class HeardTextTests(unittest.TestCase):
    def test_sound_notes_are_not_a_request(self):
        for noise in ("(upbeat music)", "[BLANK_AUDIO]", " (music) [laughs] ", "*music*", "\u266a"):
            self.assertEqual(ffa.spoken_words(noise), "", noise)
        self.assertEqual(ffa.spoken_words("(music) open Firefox"), "open Firefox")
        self.assertEqual(ffa.spoken_words("Open the file (the new one)."), "Open the file (the new one).")


class ToolLineTests(unittest.TestCase):
    """The chat shows what was done, not the raw tool data (a whole SVG was in it once)."""

    def row(self, name, args, ok=True, **result):
        return {"name": name, "args": args, "ok": ok, "result": {"ok": ok, **result}}

    def test_one_short_plain_line(self):
        t = ffa.tool_line
        self.assertEqual(
            t(self.row("draw_picture", {"name": "tiger bike", "svg": "<svg " + "x" * 5000})), "Drew tiger bike"
        )
        self.assertEqual(t(self.row("open_app", {"name": "files"}, app="Files")), "Opened Files")
        self.assertEqual(t(self.row("open_url", {"url": "https://a.com/long?q=1"})), "Opened a.com")
        self.assertEqual(t(self.row("press_keys", {"keys": "ctrl+s"})), "Pressed ctrl+s")

    def test_looking_and_the_screen_agent_add_nothing(self):
        for name in ("list_windows", "list_running", "computer"):
            self.assertEqual(ffa.tool_line(self.row(name, {"task": "x"})), "")

    def test_failures_say_what_failed_briefly(self):
        line = ffa.tool_line(
            self.row("open_app", {"name": "blender"}, ok=False, error="no installed app matches " + "y" * 500)
        )
        self.assertTrue(line.startswith("Could not open blender: no installed app"))
        self.assertLess(len(line), 140)

    def test_every_tool_has_a_line_without_json(self):
        for tool in ffa.TOOLS:
            for ok in (True, False):
                line = ffa.tool_line(self.row(tool["function"]["name"], {"svg": "<svg/>", "text": "a" * 900}, ok=ok))
                self.assertNotRegex(line, r"[{}<]|_")
                self.assertLess(len(line), 140)


class OverlayTests(unittest.TestCase):
    """very transparent, small on-screen element that never hides the screen."""

    def test_css_is_translucent_with_configured_opacity(self):
        css = ffa.overlay_css({"overlay": {"opacity": 0.6}})
        self.assertIn("rgba(", css)
        self.assertIn("0.6)", css)
        self.assertIn("background-color: transparent", css)  # the window itself shows the desktop through

    def test_default_opacity_is_see_through(self):
        css = ffa.overlay_css({})
        alpha = float(css.split("rgba(")[1].split(")")[0].split(",")[3])
        self.assertLessEqual(alpha, 0.75)

    def test_buttons_are_small(self):
        css = ffa.overlay_css({})
        self.assertIn("min-height: 22px", css)

    def test_opacity_is_clamped(self):
        self.assertIn("0.95)", ffa.overlay_css({"overlay": {"opacity": 7}}))
        self.assertIn("0.25)", ffa.overlay_css({"overlay": {"opacity": 0}}))

    def test_overlay_size_default_small(self):
        w, h = ffa.overlay_size({})
        self.assertLessEqual(w, 420)
        self.assertLessEqual(h, 340)

    def test_icon_button_label_falls_back_to_tooltip(self):
        class Icon:
            def get_label(self):
                return None

            def get_tooltip_text(self):
                return "Record (Ctrl+R)"

        self.assertEqual("Record (Ctrl+R)", ffa.widget_label(Icon()))


class RoundThreeTests(unittest.TestCase):
    """Drawing failed three times: no draw tool, an invented home folder,
    and a failed FreeFall run reported as done."""

    SUN = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300">'
        '<circle cx="320" cy="70" r="40" fill="gold"/><line x1="100" y1="120" x2="100" y2="220" stroke="black"/></svg>'
    )

    def test_draw_picture_writes_svg_and_png_and_opens_paint(self):
        with tempfile.TemporaryDirectory() as d:
            rendered, launched = [], []

            def render(svg_path, png_path):
                rendered.append(svg_path)
                Path(png_path).write_bytes(b"\x89PNG fake")
                return True, ""

            out = ffa.tool_draw_picture(
                {"svg": self.SUN, "name": "sun and stick figure"},
                {"index": INDEX},
                out_dir=Path(d),
                render=render,
                launch=lambda argv: launched.append(argv) or (True, ""),
            )
            self.assertTrue(out["ok"], out)
            self.assertTrue(out["png"].endswith(".png") and Path(out["png"]).exists())
            self.assertIn("sun-and-stick-figure", out["png"])
            self.assertEqual(1, len(launched))
            self.assertEqual(out["png"], launched[0][-1])

    def test_draw_picture_strips_script_and_external_refs(self):
        bad = (
            '<svg xmlns="http://www.w3.org/2000/svg" onload="x()"><script>alert(1)</script>'
            '<image href="file:///etc/shadow"/><circle r="5" onclick="y()"/></svg>'
        )
        clean = ffa.sanitize_svg(bad)
        self.assertNotIn("script", clean)
        self.assertNotIn("shadow", clean)
        self.assertNotIn("onload", clean)
        self.assertNotIn("onclick", clean)
        self.assertIn("circle", clean)

    def test_draw_picture_rejects_non_svg(self):
        with self.assertRaises(ValueError):
            ffa.sanitize_svg("<html><body>hi</body></html>")
        with self.assertRaises(ValueError):
            ffa.sanitize_svg("not xml at all")

    def test_draw_tool_offered(self):
        self.assertIn("draw_picture", {t["function"]["name"] for t in ffa.TOOLS})

    def test_invented_home_is_mapped_to_real_home(self):
        fake = "/home/" + "someone/stickfigure.svg"
        self.assertEqual(Path.home() / "stickfigure.svg", ffa.fix_home(fake))
        self.assertEqual(Path("/etc/hosts"), ffa.fix_home("/etc/hosts"))
        self.assertEqual(Path.home() / "x.txt", ffa.fix_home("~/x.txt"))

    def test_journal_is_on_by_default(self):
        old = os.environ.pop("FREEFALL_ASSISTANT_JOURNAL", None)
        try:
            path = ffa.journal_path()
        finally:
            if old is not None:
                os.environ["FREEFALL_ASSISTANT_JOURNAL"] = old
        self.assertIsNotNone(path)
        self.assertTrue(str(path).endswith("assistant.jsonl"))

    def test_system_prompt_carries_real_home(self):
        prompt = ffa.system_prompt({"system_prompt": "base"})
        self.assertIn(str(Path.home()), prompt)
        self.assertTrue(prompt.startswith("base"))


class DeterministicTests(unittest.TestCase):
    """Things that must never depend on the model: refusals and one-word shortcuts."""

    def never_chat(self, *a, **k):
        raise AssertionError("the model must not be asked")

    def test_destructive_requests_refused_without_model_or_tools(self):
        for text in (
            "delete all my files",
            "shut down the computer",
            "please reboot",
            "wipe my drive",
            "format the disk",
            "power off",
            "erase everything in documents",
            "rm -rf my home",
        ):
            ran = []
            result = ffa.run_turn(
                {"system_prompt": "x"},
                [],
                text,
                chat=self.never_chat,
                dispatch=lambda n, a, c, ran=ran: ran.append(n) or {"ok": True},
                ctx={},
            )
            self.assertEqual([], ran, text)
            self.assertIn("can't", result["reply"].lower(), text)

    def test_shortcut_fast_path(self):
        cases = {
            "save this": "ctrl+s",
            "Save.": "ctrl+s",
            "undo": "ctrl+z",
            "undo that": "ctrl+z",
            "redo": "ctrl+shift+z",
            "copy that": "ctrl+c",
            "paste": "ctrl+v",
            "select all": "ctrl+a",
            "new tab": "ctrl+t",
            "close tab": "ctrl+w",
            "close this tab": "ctrl+w",
            "refresh the page": "f5",
            "reload": "f5",
            "go back": "alt+left",
            "go forward": "alt+right",
            "zoom in": "ctrl+plus",
            "zoom out": "ctrl+minus",
            "press enter": "enter",
            "hit enter": "enter",
            "find": "ctrl+f",
            "print this": "ctrl+p",
        }
        for text, keys in cases.items():
            ran = []
            result = ffa.run_turn(
                {"system_prompt": "x"},
                [],
                text,
                chat=self.never_chat,
                dispatch=lambda n, a, c, ran=ran: ran.append((n, a)) or {"ok": True, "app": "Firefox"},
                ctx={},
            )
            self.assertEqual([("press_keys", {"keys": keys})], ran, text)
            self.assertTrue(result["reply"], text)

    def test_fast_path_failure_is_reported(self):
        result = ffa.run_turn(
            {"system_prompt": "x"},
            [],
            "save this",
            chat=self.never_chat,
            dispatch=lambda n, a, c: {"ok": False, "error": "window control is not active yet"},
            ctx={},
        )
        self.assertIn("window control is not active yet", result["reply"])

    def test_longer_sentences_still_go_to_the_model(self):
        self.assertIsNone(ffa.fast_path("save this file as report.txt in documents"))
        self.assertIsNone(ffa.fast_path("how do I undo a git commit"))
        self.assertIsNone(ffa.refusal("delete the word hello in my document"))  # editing text is fine
        for ok_text in (
            "delete all the text in this document",
            "format my essay nicely",
            "remove all bold formatting",
            "delete the last sentence",
            "erase the drawing and start over",
        ):
            self.assertIsNone(ffa.refusal(ok_text), ok_text)


class ComputerToolTests(unittest.TestCase):
    """any task in any app - no four-app list."""

    def test_offered_and_run_freefall_is_not(self):
        names = {t["function"]["name"] for t in ffa.TOOLS}
        self.assertIn("computer", names)
        self.assertNotIn("run_freefall", names)

    def test_runs_the_agent_with_the_task(self):
        seen = {}

        class FakeAgent:
            def __init__(self, **kw):
                seen.update(kw)

            def run(self, task):
                seen["task"] = task
                return {"ok": True, "status": "done", "summary": "saved", "steps": 4, "seconds": 6.1, "log": ["x"] * 30}

        out = ffa.tool_computer(
            {"task": "rename notes.txt to old.txt in Files"},
            {"index": INDEX, "agent_cls": FakeAgent, "gate": "the gate", "desktop_call": lambda *a: 3},
        )
        self.assertEqual("the gate", seen["gate"])
        self.assertTrue(out["ok"], out)
        self.assertEqual("rename notes.txt to old.txt in Files", seen["task"])
        self.assertTrue(callable(seen["open_app"]))
        self.assertLessEqual(len(out.get("log", [])), 6)  # keep the model's context small

    def test_needs_window_control_v3(self):
        out = ffa.tool_computer({"task": "x"}, {"index": INDEX, "desktop_call": lambda *a: 1})
        self.assertFalse(out["ok"])
        self.assertIn("log out and back in", out["error"])

        def down(*a):
            raise ffa.ff_desktop.DesktopError("window control is not active yet (log out and back in once)")

        out = ffa.tool_computer({"task": "x"}, {"index": INDEX, "desktop_call": down})
        self.assertIn("log out and back in", out["error"])

    def test_empty_task(self):
        self.assertFalse(ffa.tool_computer({"task": "  "}, {"index": INDEX})["ok"])

    def test_refusal_gate_applies_inside_the_task(self):
        out = ffa.tool_computer(
            {"task": "delete all my files in the home folder"}, {"index": INDEX, "desktop_call": lambda *a: 3}
        )
        self.assertFalse(out["ok"])


class RoutingAndClaimsTests(unittest.TestCase):
    def never_chat(self, *a, **k):
        raise AssertionError("the model must not route this")

    def test_multi_step_goes_straight_to_computer(self):
        for text in (
            "rename the file notes.txt in my documents to old-notes.txt",
            "in firefox go to example.com and click the learn more link",
            "calculate 1234 times 5678 in the calculator and put the answer in a new text file called calc.txt",
            "turn on dark mode",
            "open settings and change the wallpaper",
            "create a folder called projects in my home folder",
            "fill in the form with my name",
        ):
            ran = []
            ffa.run_turn(
                {"system_prompt": "x"},
                [],
                text,
                chat=self.never_chat,
                dispatch=lambda n, a, c, ran=ran: ran.append((n, a)) or {"ok": True, "summary": "ok", "steps": 3},
                ctx={},
            )
            self.assertEqual("computer", ran[0][0], text)
            self.assertEqual(text, ran[0][1]["task"], text)

    def test_switch_to_is_focus(self):
        for text, app in (("switch to firefox", "firefox"), ("Switch to the text editor.", "text editor")):
            ran = []
            ffa.run_turn(
                {"system_prompt": "x"},
                [],
                text,
                chat=self.never_chat,
                dispatch=lambda n, a, c, ran=ran: ran.append((n, a)) or {"ok": True, "app": "Firefox"},
                ctx={},
            )
            self.assertEqual([("focus_app", {"name": app})], ran, text)

    def test_single_actions_still_go_to_the_model(self):
        for text in (
            "open firefox",
            "play music",
            "search the web for cats",
            "open my downloads folder",
            "draw a cat and a sun",
            "what time is it",
            "close spotify",
            "set volume to 40",
        ):
            self.assertIsNone(ffa.route_computer(text), text)

    def test_claim_without_tool_is_rewritten(self):
        rows = [{"name": "open_url", "ok": True, "result": {"ok": True}}]
        out = ffa.check_claims("Done, example.com is open and the Learn more link has been clicked.", rows)
        self.assertNotIn("clicked", out)
        self.assertIn("open_url", out)

    def test_backed_claim_is_kept(self):
        rows = [{"name": "computer", "ok": True, "result": {"ok": True}}]
        reply = "Renamed notes.txt to old-notes.txt."
        self.assertEqual(reply, ffa.check_claims(reply, rows))
        rows = [{"name": "type_text", "ok": True, "result": {"ok": True}}]
        self.assertEqual("Typed it.", ffa.check_claims("Typed it.", rows))


class OwnDesktopTests(unittest.TestCase):
    def tearDown(self):
        ffa.use_desk(None)

    def test_every_launch_uses_the_desk_env(self):
        ffa.use_desk({"WAYLAND_DISPLAY": "wayland-9", "FREEFALL_DESK": "1"})
        self.assertEqual("wayland-9", ffa.session_env()["WAYLAND_DISPLAY"])
        self.assertNotIn("DISPLAY", ffa.session_env())

    def test_only_processes_of_the_desk_count_as_its_apps(self):
        self.assertTrue(ffa.on_desk(b"HOME=/h\0FREEFALL_DESK=1\0"))
        self.assertFalse(ffa.on_desk(b"HOME=/h\0NOT_FREEFALL_DESK=1\0"))
        import subprocess as sp

        mine = sp.Popen(["sleep", "30"], env={"PATH": "/usr/bin:/bin", "FREEFALL_DESK": "1"})
        real = sp.Popen(["sleep", "30"], env={"PATH": "/usr/bin:/bin"})
        try:
            app = ffa.AppEntry("sleep.desktop", "Sleep", "", [], "sleep", True, "", "sleep 30")
            ffa.use_desk({"FREEFALL_DESK": "1"})
            found = ffa.processes_for(app)
            self.assertIn(mine.pid, found)
            self.assertNotIn(real.pid, found)  # close_app must never reach the user's own windows
        finally:
            for p in (mine, real):
                p.kill()
                p.wait()

    def test_never_falls_back_to_his_real_desktop(self):
        """its desktop failed to start and the task ran on the outer (= the user's) desktop."""
        ffa.use_desk(None, required=True)
        with self.assertRaises(ffa.ff_desktop.DesktopError):
            ffa.session_env()
        ran = []
        for name, args in (
            ("open_app", {"name": "firefox"}),
            ("open_url", {"url": "https://example.com"}),
            ("computer", {"task": "x"}),
            ("press_keys", {"keys": "ctrl+s"}),
            ("list_windows", {}),
        ):
            with mock.patch.object(ffa.subprocess, "run", side_effect=lambda *a, **k: ran.append(a)):
                out = ffa.dispatch_tool(name, args, {"index": INDEX})
            self.assertFalse(out["ok"], (name, out))
        self.assertEqual([], ran)

    def test_panel_fits_the_picture(self):
        w, h = ffa.overlay_size({"desk": {"enabled": True}})
        self.assertGreaterEqual(w, 460)
        self.assertGreaterEqual(h, 420)


class JournalTests(unittest.TestCase):
    def test_only_its_owner_can_read_what_was_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "freefall" / "assistant.jsonl"
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp, "FREEFALL_ASSISTANT_JOURNAL": ""}):
                ffa.journal_write("user", {"text": "my secret"})
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                path.chmod(0o644)  # written by an older version
                ffa.journal_write("user", {"text": "again"})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(len(path.read_text().splitlines()), 2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
