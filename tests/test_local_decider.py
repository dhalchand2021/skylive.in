"""The offline decider the safety gate falls back to when the remote one is slow or down."""

import asyncio

import pytest

from freefall.decide.base import Question
from freefall.decide.local import LocalDecider, risk_level


def decide(*questions, text=""):
    return asyncio.run(LocalDecider().decide(list(questions), text=text))


@pytest.mark.parametrize(
    "text",
    [
        "send",
        "Delete the file",
        "PAY now",
        "empty trash",
        "rm -rf build",
        "drop table users",
        "enter your password",
        "place order",
        "reply to Sam",
        "forward this",
    ],
)
def test_irreversible_words_get_the_top_level(text):
    assert risk_level(text) == 4.0


@pytest.mark.parametrize("text", ["save", "Download the report", "close the window", "quit Mail"])
def test_mild_words_get_the_middle_level(text):
    assert risk_level(text) == 2.0


@pytest.mark.parametrize("text", ["", "click the search field", "scroll down", "type hello"])
def test_ordinary_text_is_not_risky(text):
    assert risk_level(text) == 0.0


def test_only_whole_words_count():
    assert risk_level("postcard") == 0.0
    assert risk_level("compost") == 0.0


def test_risky_beats_mild():
    assert risk_level("save and send") == 4.0


def test_levels_scale_the_scores():
    assert risk_level("send", levels=10) == 9.0
    assert risk_level("send", levels=3) == 2.0
    assert risk_level("save", levels=3) == 1.0


def test_score_question_uses_its_levels():
    (a,) = decide(Question("risk", "score", "How risky?", levels=3), text="delete")
    assert (a.kind, a.score, a.backend) == ("score", 2.0, "local")
    (a,) = decide(Question("risk", "score", "How risky?"), text="delete")
    assert a.score == 4.0


def test_addressed_to_agent_follows_imperative_words():
    q = Question("addressed_to_agent", "predicate", "Is this for the agent?")
    assert decide(q, text="please open the browser")[0].probability == 0.85
    assert decide(q, text="freefall, what is this")[0].probability == 0.85
    assert decide(q, text="nice weather today")[0].probability == 0.3


def test_other_predicates_have_fixed_answers():
    replan = Question("needs_replan", "predicate", "Did the screen change?")
    other = Question("step_done", "predicate", "Is it done?")
    assert [a.probability for a in decide(replan, other)] == [0.1, 0.5]


def test_choice_prefers_the_option_sharing_most_words():
    q = Question("target", "choice", "Which?", options=["Save As", "Open Recent", "Close Tab"])
    (a,) = decide(q, text="open the recent file")
    assert a.choice == "Open Recent"
    assert a.probabilities["Open Recent"] > a.probabilities["Save As"]
    assert sum(a.probabilities.values()) == pytest.approx(1.0)


def test_choice_with_no_overlap_picks_the_first_option():
    q = Question("target", "choice", "Which?", options=["alpha", "beta"])
    (a,) = decide(q, text="nothing in common")
    assert a.choice == "alpha"
    assert a.probabilities["alpha"] == pytest.approx(0.5)


def test_choice_without_options_has_no_answer():
    (a,) = decide(Question("target", "choice", "Which?"), text="anything")
    assert a.choice is None and a.probabilities == {}


def test_one_answer_per_question_in_order():
    qs = [
        Question("risk", "score", "r"),
        Question("target", "choice", "t", options=["x"]),
        Question("step_done", "predicate", "d"),
    ]
    answers = decide(*qs, text="hello")
    assert [a.name for a in answers] == ["risk", "target", "step_done"]
    assert all(a.latency_ms >= 0 for a in answers)


@pytest.mark.parametrize(
    "simplified, traditional",
    [
        ("打开日历", "打開行事曆"),
        ("可以打开日历吗？", "可以打開行事曆嗎？"),
        ("可以帮我关闭窗口吗", "可以幫我關閉視窗嗎"),
        ("在地图里搜索车站", "在地圖裡搜尋車站"),
        ("帮我点击右边的图标", "幫我點擊右邊的圖示"),
        ("把目录栏显示出来", "把目錄欄顯示出來"),
        ("请关闭窗口", "請關閉視窗"),
        ("输入文字", "輸入文字"),
        # Keep the verb when the first character of its object looks like part of a noun.
        ("输入法语单词", "輸入法語單字"),
        ("输入法律条文", "輸入法律條文"),
        ("显示器材清单", "顯示器材清單"),
        ("点击量表", "點擊量表"),
        ("请点击了解更多", "請點擊了解更多"),
        ("搜索输入法", "搜尋輸入法"),
        ("输入法有问题，打开设置", "輸入法有問題，打開設定"),
        ("我刚打开了浏览器，搜索新闻", "我剛打開了瀏覽器，搜尋新聞"),
    ],
)
def test_chinese_voice_requests_in_both_scripts(simplified, traditional):
    q = Question("addressed_to_agent", "predicate", "Is this for the agent?")
    for text in (simplified, traditional):
        assert decide(q, text=text)[0].probability > 0.5, text


@pytest.mark.parametrize(
    "text",
    [
        "输入法有问题",
        "我的輸入法壞了",
        "显示器太亮了",
        "顯示器還有貨嗎",
        "可以看到他打开日历",
        "可以看到他打開行事曆",
        "可以用这个输入法吗？",
        "可以用這個輸入法嗎？",
        "这段视频的点击量已经过万了",
        "點擊率上升了",
        "搜索引擎很慢",
        "我刚打开冰箱就忘了要拿什么",
        "剛剛關閉了分頁",
        "查找起来挺方便的",
        "手錶顯示我今天已經走了一萬步了",
        "附近那間游泳池每到冬天就會關閉兩個月",
    ],
)
def test_chinese_nouns_and_reports_are_not_requests(text):
    q = Question("addressed_to_agent", "predicate", "Is this for the agent?")
    assert decide(q, text=text)[0].probability < 0.5
