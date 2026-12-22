"""After Return or open, wait for the screen to go still before the next screenshot."""

import asyncio
import time
from types import SimpleNamespace

from freefall.brain.loop import Brain
from freefall.brain.prompt import ELEMENT_PROMPT
from freefall.config import Config


def test_off_by_default():
    assert Config().settle_quiet_s == 0.0


def test_until_quiet_waits_for_changes_to_stop_and_is_bounded():
    ring = SimpleNamespace(changes=0)
    me = SimpleNamespace(ring=ring, _page_loading=lambda: False)

    async def busy_page():  # the page keeps changing for 0.5 s, then stops
        for _ in range(5):
            await asyncio.sleep(0.1)
            ring.changes += 1

    async def run(quiet):
        t = time.monotonic()
        await asyncio.gather(Brain._until_quiet(me, quiet), busy_page())
        return time.monotonic() - t

    took = asyncio.run(run(0.3))
    assert 0.7 <= took < 1.5  # 0.5 s of changes, then 0.3 s still
    ring.changes = 0

    async def forever():
        t = time.monotonic()
        stop = False

        async def flicker():
            while not stop:
                await asyncio.sleep(0.05)
                ring.changes += 1

        task = asyncio.create_task(flicker())
        await Brain._until_quiet(me, 0.3, max_s=0.6)
        stop = True
        await task
        return time.monotonic() - t

    assert asyncio.run(forever()) < 1.0  # a screen that never stops: capped


def test_the_model_is_told_type_appends_and_not_to_retype():
    assert "press cmd+a right before type" in ELEMENT_PROMPT
    assert "never type it a second time" in ELEMENT_PROMPT


def test_the_server_passes_the_setting_to_the_brain():
    from pathlib import Path
    import freefall.server.session as session

    assert "settle_quiet_s=cfg.settle_quiet_s" in Path(session.__file__).read_text()
    from freefall.brain.loop import BrainConfig

    assert BrainConfig().settle_quiet_s == 0.0


def test_waits_while_the_browser_shows_stop_loading():
    from freefall.elements import ElementTable

    stop = {"role": "button", "title": "Stop loading this page", "x": 1, "y": 1, "w": 5, "h": 5}
    reload = {"role": "button", "title": "Reload this page", "x": 1, "y": 1, "w": 5, "h": 5}
    store = SimpleNamespace(latest=ElementTable("t1", 1, 100, 100, {1: stop}))
    me = SimpleNamespace(ring=SimpleNamespace(changes=0), elements=store)
    me._page_loading = lambda: Brain._page_loading(me)
    assert me._page_loading()

    async def loads():
        await asyncio.sleep(1.0)
        store.latest = ElementTable("t2", 2, 100, 100, {1: reload})

    async def run():
        t = time.monotonic()
        await asyncio.gather(Brain._until_quiet(me, 0.2, max_s=0.5, loading_max_s=3.0), loads())
        return time.monotonic() - t

    took = asyncio.run(run())
    assert 1.0 <= took < 1.6  # waited for the page, not just 0.2 s of stillness
    assert not me._page_loading()
