"""Browser shortcuts (find bar, back, forward, reload, new tab) run locally
only when a known browser is the app input goes to: the target app, else the
app the client reports in front. Elsewhere the same keys do something else
(cmd+r is Run in Xcode and Reply in Mail, cmd+[ outdents in code editors), so
the phrase goes to the model as before. Undo stays global. No TCP, model or
real input."""

import asyncio

import pytest

from brain_host import as_brain_host
from test_instant import NoNetwork, ack, client, send, until

from freefall import instant

BROWSER_PHRASES = ["Open the find bar.", "find", "go back", "go forward", "reload", "refresh", "new tab", "atrás"]
NOT_BROWSERS = [
    "Tor",
    "Tor Browser Launcher",
    "Mullvad",
    "Mullvad VPN",
    "Xcode",
    "Mail",
    "Visual Studio Code",
    "Code",
    "Cursor",
    "Sublime Text",
    "code.exe",
    "Outlook",
    "Finder",
    "Arcade",  # a name that only starts like a browser
    "",
    None,  # the brain does not know the app (no target, nothing reported)
]
BROWSERS = [
    "Tor Browser",
    "Mullvad Browser",
    "mullvad browser.exe",
    "LibreWolf",
    "Floorp",
    "Waterfox",
    "Safari",
    "Safari Technology Preview",
    "Google Chrome",
    "Google Chrome Canary",
    "chrome.exe",
    "Chromium",
    "Firefox",
    "Firefox Developer Edition",
    "firefox",
    "Microsoft Edge",
    "msedge.exe",
    "Arc",
    "Brave Browser",
    "Opera",
    "Vivaldi",
    "Orion",
    "Zen",
]


@pytest.mark.parametrize("app", NOT_BROWSERS)
@pytest.mark.parametrize("platform", ["macos", "windows", "linux"])
def test_browser_shortcuts_go_to_the_model_outside_a_browser(app, platform):
    for text in BROWSER_PHRASES:
        assert instant.match(text, platform=platform, app=app) is None, (app, text)


@pytest.mark.parametrize("app", BROWSERS)
def test_browser_shortcuts_run_locally_in_a_browser(app):
    assert instant.is_browser(app)
    assert instant.match("reload", platform="macos", app=app).keys == ("cmd", "r")
    assert instant.match("go back", platform="windows", app=app).keys == ("alt", "left")


@pytest.mark.parametrize("app", [r"C:\Program Files\Google\Chrome\Application\chrome.exe", "D:/Apps/Firefox.EXE"])
def test_windows_browser_executable_paths_use_local_shortcuts(app):
    assert instant.match("reload", platform="windows", app=app).keys == ("control", "r")
    assert instant.match("go back", platform="windows", app=app).keys == ("alt", "left")
    for platform in ("macos", "linux"):
        assert instant.match("reload", platform=platform, app=app) is None


@pytest.mark.parametrize(
    "app",
    [
        r"C:\Chrome\Code.exe",
        r"C:\Apps\chrome.exe.bak",
        r"C:\Apps\Firefox Helper.exe",
        r".\chrome.exe",
        r"C:\Apps\chrome",
    ],
)
def test_windows_paths_need_a_recognized_browser_executable(app):
    assert instant.match("reload", platform="windows", app=app) is None


@pytest.mark.parametrize(
    "exe", ["Firefox Helper.exe", "Google Chrome Installer.exe", "Brave Update.EXE", "Microsoft Edge WebView2.exe"]
)
def test_windows_browser_helpers_do_not_get_shortcuts_by_name_or_path(exe):
    for app in (exe, "C:\\Apps\\" + exe):
        for text in BROWSER_PHRASES:
            assert instant.match(text, platform="windows", app=app) is None, (app, text)


@pytest.mark.parametrize(
    "app", ["Firefox Installer", "Google Chrome Update", "Brave Helper", "Microsoft Edge WebView2"]
)
def test_windows_private_executable_stems_are_not_display_names(app):
    for text in BROWSER_PHRASES:
        assert instant.match(text, platform="windows", app=app, private_target=True) is None
    assert instant.match("undo", platform="windows", app=app, private_target=True).keys == ("control", "z")


@pytest.mark.parametrize("stem", [" Chrome", "Firefox ", "Google  Chrome"])
def test_windows_private_names_keep_significant_spaces(stem):
    for app in (stem, stem + ".exe", "C:\\Apps\\" + stem + ".exe"):
        assert instant.match("reload", platform="windows", app=app, private_target=True) is None
    assert instant.match("reload", platform="windows", app=stem).keys == ("control", "r")


def test_windows_reload_with_a_full_target_path_needs_no_model(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    net = NoNetwork(monkeypatch)
    target = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

    async def run():
        async with client("dry-run") as (ws, s):
            s.target_app = target
            s.capture_mode = "app"
            await send(ws, "client.state", held=[], frontmost_app="Code")
            await send(ws, "input.text.append", text="reload")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press control+r"
            await ack(ws, c)
            await until(ws, "task.updated", state="done")
            await asyncio.wait_for(s.job, 1)
            assert s.target_app == target

    asyncio.run(run())
    assert net.calls == []


@pytest.mark.parametrize("app", ["Xcode", "Mail", "Visual Studio Code", None])
def test_undo_stays_global(app):
    assert instant.match("undo", platform="macos", app=app).keys == ("cmd", "z")
    assert instant.match("deshacer", platform="windows", app=app).keys == ("control", "z")


@pytest.mark.parametrize("app", ["Xcode", None])
def test_open_the_find_bar_is_not_opened_as_an_app(app):
    # Without the shortcut, "open the find bar" must not fall through to
    # `open "find bar"`.
    assert instant.match("open the find bar", platform="macos", app=app) is None


@pytest.mark.parametrize("front", ["Xcode", "Mail", "Visual Studio Code"])
def test_reload_with_xcode_mail_or_an_editor_in_front_presses_nothing(monkeypatch, front):
    """Over the wire: with the app the client reports in front not a browser,
    "reload" is not an instant cmd+r; it goes to the model (stopped here
    before it is built, so no command is ever sent)."""
    as_brain_host(monkeypatch, "macos")
    NoNetwork(monkeypatch)
    models, planned = [], []
    monkeypatch.setattr(instant, "plan", lambda *a, **k: planned.append(a) or [])

    def to_the_model(*args, **kwargs):
        models.append(args[:1])
        raise ValueError("test: the phrase reached the model")

    monkeypatch.setattr("freefall.server.session.get_provider", to_the_model)
    # The session's planner spec (openai:) must pass the missing-key check to
    # reach the stand-in above; nothing is sent.
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def run():
        async with client("background") as (ws, s):
            await send(ws, "client.state", held=[], frontmost_app=front)
            await send(ws, "input.text.append", text="reload")
            await until(ws, "error")
            assert models and not s.acted

    asyncio.run(run())
    assert models and planned == []


def test_reload_with_a_browser_in_front_runs_locally(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    net = NoNetwork(monkeypatch)

    async def run():
        async with client("background") as (ws, s):
            await send(ws, "client.state", held=[], frontmost_app="Safari")
            await send(ws, "input.text.append", text="reload")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press cmd+r"
            await ack(ws, c)
            await until(ws, "task.updated", state="done")
            await asyncio.wait_for(s.job, 1)

    asyncio.run(run())
    assert net.calls == []


@pytest.mark.parametrize(
    "platform, target, front, instant_reload",
    [
        ("macos", "Xcode", "Safari", False),
        ("macos", "Google Chrome", None, True),
        ("macos", "Firefox Developer Edition", "Mail", True),
        ("windows", "Firefox Installer", "Firefox", False),
        ("windows", "Firefox", "Code", True),
        ("windows", None, "Firefox Developer Edition", True),
    ],
)
def test_the_target_app_decides_over_the_frontmost_report(monkeypatch, platform, target, front, instant_reload):
    """With a target app, input goes there: a Safari report in front does
    not make reload instant when the target is Xcode, and a browser target
    needs no report."""
    as_brain_host(monkeypatch, platform)
    seen, models = [], []
    real = instant.match

    def to_the_model(*args, **kwargs):
        models.append(args[:1])
        raise ValueError("test: the phrase reached the model")

    monkeypatch.setattr("freefall.server.session.get_provider", to_the_model)
    # The session's planner spec (openai:) must pass the missing-key check to
    # reach the stand-in above; nothing is sent.
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(instant, "match", lambda *a, **k: seen.append(k.get("app")) or real(*a, **k))

    async def run():
        async with client("dry-run") as (ws, s):
            s.target_app = target
            s.capture_mode = "app" if target else "screen"
            await send(ws, "client.state", held=[], frontmost_app=front)
            await send(ws, "input.text.append", text="reload")
            if instant_reload:
                assert (await until(ws, "computer.safety.finished"))["outcome"] == "allow"
            else:
                await until(ws, "error")

    asyncio.run(run())
    assert seen == [target or front]
    assert bool(models) is not instant_reload
