"""FreeFall's own Chrome profile: its own sign-ins, and the owner's when copying them is switched on."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "clients/linux-desk"))
import ff_chrome  # noqa: E402

SQL = (
    "CREATE TABLE meta(key TEXT, value TEXT);INSERT INTO meta VALUES('version','{v}');"
    "CREATE TABLE cookies(host_key TEXT, name TEXT, encrypted_value BLOB, last_update_utc INTEGER);"
    "CREATE UNIQUE INDEX cookies_unique_index ON cookies(host_key, name);"
)


def jar(profile: Path, rows, version="24") -> Path:
    path = profile / "Default" / "Cookies"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SQL.format(v=version))
    db.executemany("INSERT INTO cookies VALUES(?,?,?,?)", rows)
    db.commit()
    db.close()
    return path


def read(profile: Path) -> dict:
    db = sqlite3.connect(profile / "Default" / "Cookies")
    out = {(h, n): v for h, n, v in db.execute("SELECT host_key,name,encrypted_value FROM cookies")}
    db.close()
    return out


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.owner, self.own = Path(tmp.name) / "owner", Path(tmp.name) / "own"

    def test_first_run_copies_logins_but_not_cards_history_or_caches(self):
        jar(self.owner, [("a.com", "sid", b"v11x", 5)])
        for rel in (
            "Local Storage/leveldb/1.ldb",
            "IndexedDB/x/1.ldb",
            "Login Data",
            "Web Data",
            "History",
            "Cache/big",
            "Sessions/s",
            "Sync Data/d",
            "Preferences",
        ):
            f = self.owner / "Default" / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("owner")
        out = ff_chrome.sync_logins(self.owner, self.own)
        self.assertEqual((out["ok"], out["first"], out["cookies"]), (True, True, 1))
        d = self.own / "Default"
        self.assertEqual(read(self.own)[("a.com", "sid")], b"v11x")
        self.assertTrue(
            (d / "Local Storage/leveldb/1.ldb").exists()
            and (d / "IndexedDB/x/1.ldb").exists()
            and (d / "Login Data").exists()
        )
        for rel in ("Web Data", "History", "Cache", "Sessions", "Sync Data"):
            self.assertFalse((d / rel).exists(), rel)
        self.assertIs(json.loads((d / "Preferences").read_text())["signin"]["allowed"], False)
        self.assertEqual(os.stat(self.own).st_mode & 0o777, 0o700)

    def test_later_runs_take_newer_logins_and_keep_its_own(self):
        owner = jar(self.owner, [("a.com", "sid", b"old", 5), ("b.com", "sid", b"owner", 5)])
        ff_chrome.sync_logins(self.owner, self.own)
        db = sqlite3.connect(self.own / "Default" / "Cookies")
        db.execute("INSERT INTO cookies VALUES('own.com','sid',x'01',9)")
        db.execute("UPDATE cookies SET encrypted_value=x'02', last_update_utc=99 WHERE host_key='b.com'")
        db.commit()
        db.close()
        db = sqlite3.connect(owner)
        db.execute("UPDATE cookies SET encrypted_value=x'03', last_update_utc=50 WHERE host_key='a.com'")
        db.execute("INSERT INTO cookies VALUES('new.com','sid',x'04',50)")
        db.commit()
        db.close()
        out = ff_chrome.sync_logins(self.owner, self.own)
        self.assertEqual((out["first"], out["cookies"]), (False, 2))
        self.assertEqual(
            read(self.own),
            {
                ("a.com", "sid"): b"\x03",
                ("b.com", "sid"): b"\x02",
                ("own.com", "sid"): b"\x01",
                ("new.com", "sid"): b"\x04",
            },
        )

    def test_logins_are_only_copied_when_the_config_says_so(self):
        cfg = self.owner.parent / "assistant.json"
        for text, want in (
            ('{"copy_logins": true}', True),
            ('{"copy_logins": false}', False),
            ("{}", False),
            ('{"copy_logins": "no"}', False),
            ("not json", False),
        ):
            cfg.write_text(text)
            self.assertIs(ff_chrome.may_copy(cfg), want, text)
        self.assertIs(ff_chrome.may_copy(self.owner.parent / "absent.json"), False)
        jar(self.owner, [("a.com", "s", b"new", 2)])
        out = ff_chrome.sync_logins(self.owner, self.own, copy=False)
        self.assertEqual((out["ok"], out["cookies"], out["copy"]), (True, 0, False))
        self.assertFalse((self.own / "Default" / "Cookies").exists())
        self.assertFalse((self.own / ff_chrome.SEEDED).exists())  # switching it on later still copies everything
        self.assertFalse(json.loads((self.own / "Default" / "Preferences").read_text())["signin"]["allowed"])

    def test_his_profile_is_never_written(self):
        path = jar(self.owner, [("a.com", "sid", b"x", 5)])
        before = (path.read_bytes(), path.stat().st_mtime_ns, sorted(os.listdir(path.parent)))
        ff_chrome.sync_logins(self.owner, self.own)
        ff_chrome.sync_logins(self.owner, self.own)
        self.assertEqual(before, (path.read_bytes(), path.stat().st_mtime_ns, sorted(os.listdir(path.parent))))

    def test_chrome_signin_is_off_before_every_start(self):
        """with it on, Chrome dropped every copied Google login (no Chrome account behind them)."""
        jar(self.owner, [("a.com", "sid", b"x", 5)])
        ff_chrome.sync_logins(self.owner, self.own)
        prefs = self.own / "Default" / "Preferences"
        prefs.write_text(json.dumps({"signin": {"allowed": True, "x": 1}, "other": 2}))
        ff_chrome.sync_logins(self.owner, self.own)
        got = json.loads(prefs.read_text())
        self.assertEqual(got["signin"], {"allowed": False, "allowed_on_next_startup": False, "x": 1})
        self.assertEqual(got["other"], 2)

    def test_google_is_never_copied_and_its_own_google_login_stays(self):
        """two browsers on one Google session ended it. Google needs one sign-in of its own here."""
        rows = [
            (h, "SID", b"owner", 50)
            for h in (".google.com", "accounts.google.com", ".youtube.com", ".google.co.uk", "mail.google.com")
        ]
        jar(
            self.owner,
            [
                *rows,
                ("a.com", "sid", b"x", 5),
                ("notgoogle.com", "sid", b"x", 5),
                ("google.com.evil.net", "sid", b"x", 5),
            ],
        )
        out = ff_chrome.sync_logins(self.owner, self.own)
        kept = {("a.com", "sid"), ("notgoogle.com", "sid"), ("google.com.evil.net", "sid")}
        self.assertEqual((set(read(self.own)), out["cookies"]), (kept, 3))
        db = sqlite3.connect(self.own / "Default" / "Cookies")
        db.execute("INSERT INTO cookies VALUES('.google.com','SID',x'01',9)")
        db.commit()
        db.close()
        ff_chrome.sync_logins(self.owner, self.own)
        self.assertEqual(read(self.own)[(".google.com", "SID")], b"\x01")

    def test_damaged_settings_do_not_stop_it(self):
        (self.own / "Default").mkdir(parents=True)
        (self.own / "Default" / "Preferences").write_text("{half")
        self.assertTrue(ff_chrome.sync_logins(self.owner, self.own)["ok"])

    def test_other_database_version_is_left_alone(self):
        jar(self.owner, [("a.com", "sid", b"x", 5)], version="25")
        jar(self.own, [("a.com", "sid", b"own", 1)], version="24")
        (self.own / ff_chrome.SEEDED).write_text("")
        out = ff_chrome.sync_logins(self.owner, self.own)
        self.assertFalse(out["ok"])
        self.assertEqual(read(self.own)[("a.com", "sid")], b"own")

    def test_no_chrome_profile_is_not_an_error(self):
        out = ff_chrome.sync_logins(self.owner, self.own)
        self.assertEqual((out["ok"], out["cookies"]), (True, 0))

    def test_a_failed_first_copy_is_retried(self):
        jar(self.owner, [("a.com", "sid", b"x", 5)]).write_bytes(b"not a database, long enough to fail" * 50)
        self.assertFalse(ff_chrome.sync_logins(self.owner, self.own)["ok"])
        (self.owner / "Default" / "Cookies").unlink()
        jar(self.owner, [("a.com", "sid", b"x", 5)])
        self.assertTrue(ff_chrome.sync_logins(self.owner, self.own)["first"])


class LaunchTests(unittest.TestCase):
    def test_running_means_a_live_chrome_holds_the_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            self.assertFalse(ff_chrome.running(p))
            os.symlink(f"host-{os.getpid()}", p / "SingletonLock")
            self.assertFalse(ff_chrome.running(p))  # alive, but not a Chrome: a stale lock with a reused pid
            self.assertTrue(ff_chrome.running(p, exe=lambda pid: "/opt/google/chrome/chrome"))
            (p / "SingletonLock").unlink()
            os.symlink("host-999999999", p / "SingletonLock")
            self.assertFalse(ff_chrome.running(p, exe=lambda pid: ""))

    def test_command_uses_real_bus_for_the_keyring_and_the_desk_for_the_window(self):
        env = {
            "XDG_RUNTIME_DIR": "/run/user/7/freefall-desk",
            "DBUS_SESSION_BUS_ADDRESS": "unix:abstract=x",
            "FREEFALL_DESK": "1",
            "DISPLAY": ":2",
        }
        argv, out = ff_chrome.command(["https://a.com"], env, Path("/p"), 9334)
        self.assertEqual(out["DBUS_SESSION_BUS_ADDRESS"], "unix:path=/run/user/7/bus")
        self.assertEqual(
            (out["XDG_RUNTIME_DIR"], out["WAYLAND_DISPLAY"], out["FREEFALL_DESK"]), ("/run/user/7", "wayland-7", "1")
        )
        self.assertNotIn("DISPLAY", out)
        for flag in (
            "--user-data-dir=/p",
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=9334",
            "--disable-sync",
            "--allow-browser-signin=false",
            "--ozone-platform=wayland",
        ):
            self.assertIn(flag, argv)
        self.assertEqual(argv[-1], "https://a.com")
        self.assertNotIn("--password-store=basic", argv)

    def test_refuses_outside_freefalls_desktop(self):
        with self.assertRaises(RuntimeError):
            ff_chrome.command([], {"XDG_RUNTIME_DIR": "/run/user/7"}, Path("/p"), 9334)


if __name__ == "__main__":
    unittest.main()
