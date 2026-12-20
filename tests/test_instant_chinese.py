"""Simplified Chinese instant phrases (#929): exact matches run locally with
no model call; anything longer or with an object goes to the model, and the
browser-only shortcuts keep the same browser gate as English and Spanish."""

import pytest

from freefall.instant import Intent, match

SCROLL_DOWN = Intent("scroll", dy=360)
SCROLL_UP = Intent("scroll", dy=-360)
PAGE_DOWN = Intent("scroll", pages=1.0)
PAGE_UP = Intent("scroll", pages=-1.0)

# (phrase, expected intent, needs a browser)
PHRASES = [
    ("向下滚动", SCROLL_DOWN, False),
    ("往下滚", SCROLL_DOWN, False),
    ("下滚", SCROLL_DOWN, False),
    ("向上滚动", SCROLL_UP, False),
    ("往上滚", SCROLL_UP, False),
    ("上滚", SCROLL_UP, False),
    ("下一页", PAGE_DOWN, False),
    ("向下翻页", PAGE_DOWN, False),
    ("往下翻一页", PAGE_DOWN, False),
    ("上一页", PAGE_UP, False),
    ("向上翻页", PAGE_UP, False),
    ("往上翻一页", PAGE_UP, False),
    ("查找", Intent("press", keys=("cmd", "f")), True),
    ("页面内查找", Intent("press", keys=("cmd", "f")), True),
    ("后退", Intent("press", keys=("cmd", "[")), True),
    ("返回上一页", Intent("press", keys=("cmd", "[")), True),
    ("前进", Intent("press", keys=("cmd", "]")), True),
    ("刷新", Intent("press", keys=("cmd", "r")), True),
    ("刷新页面", Intent("press", keys=("cmd", "r")), True),
    ("重新加载", Intent("press", keys=("cmd", "r")), True),
    ("新标签页", Intent("press", keys=("cmd", "t")), True),
    ("打开新标签页", Intent("press", keys=("cmd", "t")), True),
    ("撤销", Intent("press", keys=("cmd", "z")), False),
    ("撤回", Intent("press", keys=("cmd", "z")), False),
    ("下一个标签页", Intent("press", keys=("control", "tab")), False),
    ("上一个标签页", Intent("press", keys=("control", "shift", "tab")), False),
    ("放大", Intent("press", keys=("cmd", "=")), False),
    ("缩小", Intent("press", keys=("cmd", "-")), False),
    ("点击", Intent("click"), False),
    ("点一下", Intent("click"), False),
    ("双击", Intent("click", count=2), False),
    ("右键", Intent("click", button="right"), False),
    ("右击", Intent("click", button="right"), False),
]


@pytest.mark.parametrize("phrase, expected, needs_browser", PHRASES)
def test_every_chinese_phrase_matches_exactly(phrase, expected, needs_browser):
    app = "Safari" if needs_browser else "Notes"
    assert match(phrase, platform="macos", app=app) == expected


@pytest.mark.parametrize("phrase, expected, _", [p for p in PHRASES if p[2]])
def test_browser_only_phrases_stay_outside_a_browser(phrase, expected, _):
    assert match(phrase, platform="macos", app="Notes") is None
    assert match(phrase, platform="macos", app=None) is None


def test_polite_prefixes_and_final_punctuation_are_stripped():
    assert match("请向下滚动", platform="macos", app="Safari") == SCROLL_DOWN
    assert match("帮我撤销。", platform="macos", app="Notes") == Intent("press", keys=("cmd", "z"))
    assert match("刷新！", platform="macos", app="Chrome") == Intent("press", keys=("cmd", "r"))


def test_near_misses_go_to_the_model():
    for text in (
        "后退然后搜索",  # two requests in one
        "刷新一下邮件",  # an object after the phrase
        "向下滚动到评论区",  # a destination
        "点击发送按钮",  # a target the model must find
        "打开微信",  # open <app> is its own discussion (#929 scope)
        "输入你好",  # type <text> likewise
        "放大两倍",  # a degree the model should interpret
    ):
        assert match(text, platform="macos", app="Safari") is None, text


def test_quoted_chinese_text_never_matches():
    assert match('“刷新”', platform="macos", app="Safari") is None
    assert match('“点击”', platform="macos", app="Safari") is None


def test_chinese_phrases_do_not_disturb_english_or_spanish():
    assert match("scroll down", platform="macos", app="Safari") == SCROLL_DOWN
    assert match("atrás", platform="macos", app="Chrome") == Intent("press", keys=("cmd", "["))


def test_chinese_zoom_uses_ctrl_off_macos():
    assert match("放大", platform="windows", app="Edge") == Intent("press", keys=("control", "="))


def test_chinese_repeat_needs_a_recent_scroll():
    now = 100.0
    window = (now - 5.0, 0, 360)
    assert match("再来一次", platform="macos", app="Safari", last_scroll=window, now=now) == Intent("repeat", dy=360)
    assert match("再滚一点", platform="macos", app="Safari", last_scroll=window, now=now) == Intent(
        "repeat", dy=360, scale=0.5
    )
    assert match("再来一次", platform="macos", app="Safari", last_scroll=None, now=now) is None
    stale = (now - 60.0, 0, 360)
    assert match("再来一次", platform="macos", app="Safari", last_scroll=stale, now=now) is None
