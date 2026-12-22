#!/usr/bin/env python3
"""Chrome for FreeFall's own desktops, with profiles of its own.

Chrome allows one running instance per profile, so FreeFall needs its own. A site signed in to here stays signed
in. With "copy_logins": true in assistant.json, each start also takes the logins from the owner's profile: the first time cookies, site storage and saved passwords, later every
cookie that is newer over there. The owner's profile is only ever read. An agent's desktop (1 and up) has a third
profile, which also takes the sign-ins made in FreeFall's main one. Never copied: Google's cookies, payment
cards and the Google account token (both in "Web Data"), history, open tabs, sync data.

  ff_chrome.py [URL ...]   start it, or open the URLs in the running one (the desktop's Chrome launcher)
  ff_chrome.py --sync      only refresh the logins (with copy_logins on)
  ff_chrome.py --quit      ask it to close properly, so it saves what it has
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

BINARY = "/opt/google/chrome/chrome"
OWNER = Path.home() / ".config/google-chrome"
OWN = Path.home() / ".config/freefall-chrome"
PORT = int(os.environ.get("FREEFALL_CHROME_PORT", "9334"))
CONFIG = Path(__file__).resolve().parent / "assistant.json"
SEEDED = ".logins-copied"
TABS = Path.home() / ".cache/agent-browser"
SITE_STORAGE = ("Local Storage", "IndexedDB", "Login Data", "Login Data For Account")
SIGNIN_OFF = {"allowed": False, "allowed_on_next_startup": False}


# Never copied: Google ends a session it sees in two browsers at once, so a copy would also sign out the original.
# FreeFall's Chrome needs one Google sign-in of its own, which it then keeps.
_GOOGLE = re.compile(
    r"(^|\.)(google(\.[a-z]{2,3}){1,2}|youtube\.com|gmail\.com|googleusercontent\.com|googleapis\.com)$"
)


def _without_google(jar: Path) -> None:
    db = sqlite3.connect(jar)
    try:
        hosts = [h for (h,) in db.execute("SELECT DISTINCT host_key FROM cookies") if _GOOGLE.search(h)]
        db.executemany("DELETE FROM cookies WHERE host_key=?", [(h,) for h in hosts])
        db.commit()
    finally:
        db.close()


def _copy_jar(src: Path, tmp: Path) -> Path:
    """A consistent copy of a cookie database its Chrome is still writing to."""
    for attempt in range(4):
        for suffix in ("", "-journal", "-wal"):
            (tmp / ("Cookies" + suffix)).unlink(missing_ok=True)
            part = src.with_name("Cookies" + suffix)
            if part.exists():
                shutil.copyfile(part, tmp / part.name)
        try:
            db = sqlite3.connect(tmp / "Cookies")
            try:
                if db.execute("PRAGMA quick_check").fetchone()[0] == "ok":
                    db.execute("PRAGMA journal_mode=DELETE")
                    return tmp / "Cookies"
            finally:
                db.close()
        except sqlite3.DatabaseError:
            pass
        time.sleep(0.1 * (attempt + 1))
    raise RuntimeError("the Chrome cookie file could not be read")


def _merge(src: Path, dst: Path) -> int:
    """Add cookies that are missing here or newer there. Returns how many."""
    db = sqlite3.connect(dst)
    try:
        db.execute("ATTACH ? AS owner", (str(src),))
        versions = [db.execute(f"SELECT value FROM {s}.meta WHERE key='version'").fetchone() for s in ("main", "owner")]
        cols = [[r[1] for r in db.execute(f"PRAGMA {s}.table_info(cookies)")] for s in ("main", "owner")]
        if versions[0] != versions[1] or cols[0] != cols[1]:
            raise RuntimeError(
                "the two Chrome cookie files have different versions (start FreeFall's Chrome once, then retry)"
            )
        key = [r[2] for r in db.execute("PRAGMA main.index_info(cookies_unique_index)")]
        same = " AND ".join(f"m.{k}=h.{k}" for k in key)
        n = db.execute(
            "INSERT OR REPLACE INTO main.cookies SELECT h.* FROM owner.cookies h WHERE NOT EXISTS "
            f"(SELECT 1 FROM main.cookies m WHERE {same} AND m.last_update_utc>=h.last_update_utc)"
        ).rowcount
        db.commit()
        return n
    finally:
        db.close()


def _cookie_file(profile: Path) -> Path:
    newer = profile / "Default" / "Network" / "Cookies"
    return newer if newer.exists() else profile / "Default" / "Cookies"


def _signin_off(default: Path) -> None:
    """Chrome's own sign-in must be off: otherwise it signs Google accounts out that no Chrome account stands behind."""
    path = default / "Preferences"
    try:
        prefs = json.loads(path.read_text())
    except (OSError, ValueError):
        prefs = {}
    prefs["signin"] = {**(prefs.get("signin") or {}), **SIGNIN_OFF}
    new = path.with_name("Preferences.new")
    new.write_text(json.dumps(prefs))
    os.replace(new, path)


def may_copy(config: Path = CONFIG) -> bool:
    """Logins are only taken over when assistant.json says "copy_logins": true."""
    try:
        return json.loads(config.read_text()).get("copy_logins") is True
    except (OSError, ValueError, AttributeError):
        return False


def sync_logins(owner: Path = OWNER, own: Path = OWN, copy: bool = True) -> dict:
    """Bring the owner's logins into FreeFall's profile. Only call while FreeFall's Chrome is closed."""
    first = not (own / SEEDED).exists()
    out = {"ok": True, "first": first, "cookies": 0, "copy": copy}
    default = own / "Default"
    default.mkdir(parents=True, exist_ok=True)
    own.chmod(0o700)
    _signin_off(default)
    jar = _cookie_file(owner)
    if not copy or not jar.exists():
        return out
    try:
        with tempfile.TemporaryDirectory(prefix=".sync-", dir=own) as tmp:
            fresh = _copy_jar(jar, Path(tmp))
            _without_google(fresh)
            target = _cookie_file(own)
            if target.exists():
                out["cookies"] = _merge(fresh, target)
            else:
                db = sqlite3.connect(fresh)
                out["cookies"] = db.execute("SELECT count(*) FROM cookies").fetchone()[0]
                db.close()
                os.replace(fresh, target)
            target.chmod(0o600)
        if first:
            for name in SITE_STORAGE:
                src, dst = owner / "Default" / name, default / name
                if src.is_dir():
                    shutil.rmtree(dst, ignore_errors=True)
                    shutil.copytree(
                        src,
                        dst,
                        ignore=shutil.ignore_patterns("LOCK"),
                        ignore_dangling_symlinks=True,
                        copy_function=_copy_if_there,
                    )
                elif src.exists():
                    shutil.copyfile(src, dst)
                    dst.chmod(0o600)
            (own / SEEDED).write_text(str(int(time.time())))
    except (OSError, RuntimeError, sqlite3.Error, shutil.Error) as exc:
        return {**out, "ok": False, "error": str(exc)[:300]}
    return out


def _copy_if_there(src: str, dst: str) -> str:
    try:
        shutil.copyfile(src, dst)
    except FileNotFoundError:  # the owner's Chrome compacted that file away while we copied
        pass
    return dst


def place(no: int | None = None) -> tuple[Path, int]:
    """Profile and debugging port of the Chrome on desktop no."""
    no = int(os.environ.get("FREEFALL_DESK_NO") or 0) if no is None else no
    return (OWN.with_name(f"{OWN.name}-{no}"), PORT + no) if no else (OWN, PORT)


def bring_logins(no: int = 0, copy: bool = True) -> dict:
    """The newest sign-ins for the Chrome of desktop no: those made in FreeFall's main Chrome, then the owner's own."""
    profile, _port = place(no)
    if no and copy and _cookie_file(OWN).exists():
        out = sync_logins(owner=OWN, own=profile)
        if not out["ok"]:
            return out
    return sync_logins(own=profile, copy=copy)


def agents_browsing(minutes: float = 10, now=time.time) -> bool:
    """Is an agent working in a tab of the main Chrome? (the tab list of the web helper)"""
    try:
        tabs = json.loads((TABS / f"tabs-{PORT}.json").read_text()).values()
        return any(t.get("owner") and now() - t.get("last", 0) / 1000 < minutes * 60 for t in tabs)
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def _exe(pid: int) -> str:
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return ""


def running(profile: Path = OWN, exe=_exe) -> int:
    """PID of the Chrome that holds this profile, 0 if none (a lock can outlive its Chrome)."""
    try:
        pid = int(os.readlink(profile / "SingletonLock").rsplit("-", 1)[1])
    except (OSError, ValueError, IndexError):
        return 0
    return pid if Path(exe(pid)).name.startswith("chrome") else 0


def command(urls: list, env: dict, profile: Path = OWN, port: int = PORT) -> tuple[list, dict]:
    if env.get("FREEFALL_DESK") != "1":
        raise RuntimeError("this Chrome only runs on FreeFall's own desktop")
    run = re.sub(r"/freefall-desk(-\d+)?$", "", env["XDG_RUNTIME_DIR"])
    # the window belongs to FreeFall's desktop, the cookie key lives in the keyring on the real session bus
    out = {k: v for k, v in env.items() if k not in ("DISPLAY", "XAUTHORITY")}
    out.update(
        XDG_RUNTIME_DIR=run,
        DBUS_SESSION_BUS_ADDRESS=f"unix:path={run}/bus",
        WAYLAND_DISPLAY=env.get("WAYLAND_DISPLAY") or "wayland-7",
    )
    argv = [
        BINARY,
        f"--user-data-dir={profile}",
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        "--ozone-platform=wayland",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-sync",
        "--allow-browser-signin=false",
        "--hide-crash-restore-bubble",
        # agents work in tabs behind the visible one: those must go on loading and drawing
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-background-timer-throttling",
        *(() if profile == OWN else ("--disk-cache-size=100000000", "--disable-component-update")),
        *urls,
    ]
    return argv, out


def quit_chrome(profile: Path = OWN, seconds: float = 6.0) -> bool:
    pid = running(profile)
    if not pid:
        return True
    os.kill(pid, signal.SIGTERM)  # Chrome saves cookies and session on this
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not running(profile):
            return True
        time.sleep(0.1)
    return False


def main(argv: list) -> int:
    no = int(os.environ.get("FREEFALL_DESK_NO") or 0)
    profile, port = place(no)
    if argv[:1] == ["--quit"]:
        return 0 if quit_chrome(profile) else 1
    if argv[:1] == ["--sync"]:
        out = (
            {"ok": False, "error": "FreeFall's Chrome is open"}
            if running(profile)
            else bring_logins(no, copy=may_copy())
        )
        print(json.dumps(out))
        return 0 if out["ok"] else 1
    cmd, env = command(argv, dict(os.environ), profile, port)
    if not running(profile):
        out = bring_logins(no, copy=may_copy())
        if not out["ok"]:  # still start: yesterday's logins beat no browser
            print(f"ff_chrome: logins not refreshed: {out['error']}", file=sys.stderr)
    os.execve(cmd[0], cmd, env)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
