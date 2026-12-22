"""Offline recall and app isolation through the same entry point that sends follow-ups."""

from io import StringIO

import pytest

from freefall import cli
from freefall.conversation import Conversation
from freefall.providers.fake import FakeProvider
from freefall.recall import MAX_NOTES, Recall, local_scorer


def chat(monkeypatch, tmp_path, lines, *options):
    model = FakeProvider(script=["assistant-only"] * 32)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("FREEFALL_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("freefall.providers.get_provider", lambda *a, **kw: model)
    monkeypatch.setattr("sys.stdin", StringIO("\n".join(lines) + "\n"))
    assert cli.main(["chat", "--provider", "fake:test", *options]) == 0
    return [[m.content for m in call["messages"]] for call in model.calls]


def test_only_user_statements_in_this_topic_reach_the_followup(monkeypatch, tmp_path, capsys):
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            "项目代号是青松。",
            *["next"] * 8,
            "/notes",
            "/recall 项目代号",
            "/once 项目代号",
            "/new other",
            "项目代号",
            "/switch 1",
            "项目代号",
            "/recall off",
            "项目代号",
            "/recall on",
            "/drop 1",
            "项目代号",
        ],
    )
    assert sent[9] == sent[10] == ["项目代号"]
    assert "青松" in sent[11][-1] and "assistant-only" not in sent[11][-1]
    assert all("青松" not in m for m in sent[11][:-1])
    assert sent[12][-1] == sent[13][-1] == "项目代号"
    assert capsys.readouterr().out.count("1  项目代号是青松。") == 2
    assert not list(tmp_path.iterdir())


def test_opt_in_recall_only_collects_bounded_declarations():
    recall = Recall()
    recall.retire("Our codename is elm.", {})
    assert not recall.notes
    recall.enabled = True
    for line in (
        "My password is example",
        "What is the codename?",
        "我的密钥是示例",
        "我的偏好是什么？",
        "/once 我的代号是私人",
    ):
        recall.retire(line, {})
    assert not recall.notes
    for i in range(MAX_NOTES + 4):
        recall.retire(f"We prefer option {i}.", {})
    assert len(recall.notes) == MAX_NOTES
    assert len(recall.select("option")) == 3
    assert "option 0." not in str(recall.notes)


def test_update_before_eviction_pin_and_purge(monkeypatch, tmp_path):
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            "项目代号是旧值。",
            "项目代号改为新值。",
            *["next"] * 8,
            "项目代号",
            "/remember 项目代号=固定值",
            "项目代号",
            "/purge 固定值",
            "项目代号",
        ],
    )
    assert "新值" in sent[10][-1] and "旧值" not in sent[10][-1]
    assert "固定值" in sent[11][-1] and "新值" not in sent[11][-1]
    assert sent[12][-1] == "项目代号"


def test_app_contexts_isolate_history_and_preferences(monkeypatch, tmp_path):
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/remember source=ordinary",
            "/app Mail",
            "/remember style=compact",
            "draft",
            "/app Mailspring",
            "other",
            "/app MAIL.exe",
            "continue",
            "/once private",
            "/app-off",
            "normal",
            "/app-drop mail",
            "/app Mail",
            "fresh",
        ],
    )
    assert "compact" in sent[0][-1] and "ordinary" not in sent[0][-1]
    assert sent[1] == ["other"]
    assert sent[2][:2] == ["draft", "assistant-only"] and "compact" in sent[2][-1]
    assert sent[3] == ["private"]
    assert "ordinary" in sent[4][-1] and "compact" not in sent[4][-1]
    assert sent[5] == ["fresh"]


def test_missing_encoder_warns_once_and_keeps_keyword_recall(tmp_path):
    warnings = []
    score = local_scorer(tmp_path, warnings.append)
    memory = Recall()
    memory.enabled = True
    memory.retire("Our database is Postgres.", {})
    for _ in range(2):
        assert memory.select("database", score) == [(1, "Our database is Postgres.")]
    assert len(warnings) == 1


def test_semantic_only_match_and_unrelated_query(monkeypatch, tmp_path):
    def scorer(path, warn):
        return lambda q, notes: [0.86 if "meeting" in q else 0.19] * len(notes)

    monkeypatch.setattr("freefall.chat.local_scorer", scorer)
    sent = chat(
        monkeypatch,
        tmp_path,
        ["/recall on", "Our standup is on Tuesday.", *["next"] * 8, "meeting?", "weather?"],
        "--recall-model",
        str(tmp_path),
    )
    assert "Tuesday" in sent[9][-1] and sent[10][-1] == "weather?"


def test_clear_and_purge_remove_earlier_notes_and_app_data():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("Our database is Redis.", "ok")
    history.append("next", "ok")
    history.select_app("Code")
    history.selected.pins.put("database", "Redis")
    assert history.purge("redis") == 2
    assert not history.recall.notes and not history.selected.pins.items
    history.clear()
    assert not history.apps and history.selected is history


@pytest.mark.parametrize("bad", [{"notes": "text"}, {"notes": [42]}, {"enabled": "yes"}, {"notes": ["x"] * 97}])
def test_invalid_recall_data_fails_closed(bad):
    with pytest.raises(ValueError):
        Recall().restore(bad)


@pytest.mark.parametrize("gap", [0, 8])
def test_correction_while_paused_invalidates_old_value_without_learning_new_one(monkeypatch, tmp_path, gap):
    question = "When is our meeting?"
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            "Our meeting is Monday.",
            "Our database is Postgres.",
            *(["next"] * 8),
            "/recall off",
            "Our meeting is Friday.",
            *(["next"] * gap),
            "/recall on",
            "/once " + question,
            question,
            "What is our database?",
        ],
    )
    assert sent[-3] == [question]
    assert "Monday" not in str(sent[-2])
    assert ("Our meeting is Friday." in sent[-2]) == (gap == 0)
    assert "Friday" not in sent[-2][-1]
    assert "Postgres" in sent[-1][-1]


def test_paused_prompts_cannot_be_mined_later_even_after_purge_or_undo():
    history = Conversation(max_turns=3)
    history.append("Our launch is July.", "ok")
    history.recall.enabled = True
    history.append("Our location is Zurich.", "ok")
    history.recall.enabled = False
    history.append("Our address is private.", "ok")
    history.undo()
    history.purge("July")
    history.append("Our budget is 1234.", "ok")
    history.recall.enabled = True
    for _ in range(4):
        history.append("filler", "ok")
    assert history.recall.notes == ["Our location is Zurich."]


@pytest.mark.parametrize(
    ("statement", "wrong", "right"),
    [
        ("订单数据库选用 PostgreSQL 16。", "库存系统使用什么数据库？", "订单的数据库是什么版本？"),
        ("单台测试机预算是3850元。", "云服务器每月的预算是多少？", "测试机预算是多少？"),
        ("我们的仓储数据库是 SQLite。", "支付系统使用什么数据库？", "仓储系统使用什么数据库？"),
        ("Our design budget is 430.", "What is our travel budget?", "What is our design budget?"),
        ("Our billing database is Postgres.", "Which database does inventory use?", "Which database does billing use?"),
    ],
)
@pytest.mark.parametrize("semantic", [False, True])
def test_unrelated_subjects_stay_out_of_the_next_request(monkeypatch, tmp_path, statement, wrong, right, semantic):
    def scorer(path, warn):
        return lambda question, notes: [0.85] * len(notes)

    monkeypatch.setattr("freefall.chat.local_scorer", scorer)
    args = ["--recall-model", str(tmp_path)] if semantic else []
    sent = chat(monkeypatch, tmp_path, ["/recall on", statement, *(["next"] * 8), wrong, right], *args)
    assert sent[-2][-1] == wrong
    assert statement in sent[-1][-1]


@pytest.mark.parametrize(
    ("other", "matching", "question"),
    [
        (
            "Our design team budget is 430.",
            "Our engineering team budget is 870.",
            "What is the engineering team budget?",
        ),
        ("设计团队预算是430元。", "研发团队预算是870元。", "研发团队的预算是多少？"),
        (
            "Our finance department budget is 210.",
            "Our sales department budget is 720.",
            "What is the budget for the sales department?",
        ),
        ("物流部门预算是210元。", "财务部门预算是720元。", "财务部门预算是多少？"),
        (
            "Our support group database is Postgres.",
            "Our analytics group database is SQLite.",
            "Which database does the analytics group use?",
        ),
        ("设计小组数据库选用 Postgres。", "研发小组数据库选用 SQLite。", "研发小组使用什么数据库？"),
        ("Our team A budget is 430.", "Our team B budget is 870.", "What is the team B budget?"),
        ("甲团队预算是430元。", "乙团队预算是870元。", "乙团队预算是多少？"),
    ],
)
@pytest.mark.parametrize("order", ["other-only", "matching-first", "matching-last"])
def test_shared_group_label_does_not_identify_the_subject(monkeypatch, tmp_path, other, matching, question, order):
    notes = [other]
    if order != "other-only":
        notes.insert(0 if order == "matching-first" else 1, matching)
    sent = chat(monkeypatch, tmp_path, ["/recall on", *notes, *(["next"] * 8), question])
    prompt = sent[-1][-1]
    assert other not in prompt
    if order == "other-only":
        assert prompt == question
    else:
        assert matching in prompt


@pytest.mark.parametrize(
    ("question", "matching", "other"),
    [
        ("What is the team budget?", "Our team budget is 200.", "Our travel budget is 400."),
        ("团队预算是多少？", "团队预算是200元。", "差旅预算是400元。"),
        ("What is the design budget?", "Our design team budget is 200.", "Our sales team budget is 400."),
        ("研发预算是多少？", "研发团队预算是200元。", "设计团队预算是400元。"),
    ],
)
def test_group_filter_preserves_matching_notes_with_tied_scores(question, matching, other):
    recall = Recall()
    recall.enabled = True
    recall.notes = [other, matching]
    assert recall.select(question, lambda q, notes: [0.90, 0.90]) == [(2, matching)]


@pytest.mark.parametrize(
    ("other", "matching", "question"),
    [
        (
            "Our billing service database is Postgres.",
            "Our inventory service database is SQLite.",
            "Which database does the inventory service use?",
        ),
        (
            "Our billing database is Postgres.",
            "Our inventory database is SQLite.",
            "Which database does inventory use?",
        ),
        ("订单管理系统数据库选用 PostgreSQL。", "库存管理系统数据库选用 SQLite。", "库存管理系统使用什么数据库？"),
        ("订单系统数据库选用 PostgreSQL。", "库存系统数据库选用 SQLite。", "库存系统使用什么数据库？"),
        ("订单服务数据库选用 PostgreSQL。", "库存服务数据库选用 SQLite。", "库存服务使用什么数据库？"),
        (
            "Our billing management system database is Postgres.",
            "Our inventory management system database is SQLite.",
            "Which database does the inventory management system use?",
        ),
        (
            "Our search service budget is 810.",
            "Our indexing service budget is 740.",
            "What is the budget for the indexing service?",
        ),
        ("订单管理系统预算是810元。", "库存管理系统预算是740元。", "库存管理系统的预算是多少？"),
    ],
)
@pytest.mark.parametrize("tied", [False, True])
def test_service_name_selects_only_its_own_note(monkeypatch, tmp_path, other, matching, question, tied):
    def scorer(path, warn):
        return lambda q, notes: [0.9] * len(notes)

    monkeypatch.setattr("freefall.chat.local_scorer", scorer)
    options = ["--recall-model", str(tmp_path)] if tied else []
    for earlier in ([other], [matching], [other, matching], [matching, other]):
        sent = chat(monkeypatch, tmp_path, ["/recall on", *earlier, *(["next"] * 8), question], *options)
        prompt = sent[-1][-1]
        assert other not in prompt
        if matching in earlier:
            assert matching in prompt
        else:
            assert prompt == question


@pytest.mark.parametrize(
    ("question", "matching", "other"),
    [
        ("What is the service budget?", "Our service budget is 120.", "Our travel budget is 230."),
        ("Which database does service B use?", "Our service B database is SQLite.", "Our service A database is DB2."),
        ("库存管理系统的数据库是什么？", "库存数据库使用 SQLite。", "订单管理系统数据库选用 DB2。"),
        ("服务器预算是多少？", "服务器预算是700元。", "客户服务预算是120元。"),
    ],
)
def test_subject_labels_preserve_bare_labels_short_ids_and_names(question, matching, other):
    recall = Recall()
    recall.enabled = True
    recall.notes = [other, matching]
    assert recall.select(question, lambda q, notes: [0.9, 0.9]) == [(2, matching)]


def test_rejecting_a_different_database_cannot_promote_an_unrelated_note():
    recall = Recall()
    recall.enabled = True
    recall.notes = ["订单数据库选用 PostgreSQL 16。", "我们使用 GB18030 导出旧版系统账单。"]
    assert recall.select("库存系统使用什么数据库？", lambda q, notes: [0.59, 0.50]) == []
    recall.notes.append("库存数据库使用 SQLite。")
    assert recall.select("库存系统使用什么数据库？", lambda q, notes: [0.88, 0.50, 0.76]) == [(3, recall.notes[2])]


@pytest.mark.parametrize(
    ("question", "matching", "other"),
    [
        (
            "What is the service budget?",
            "Our service budget is 120.",
            "Our billing service database is Postgres.",
        ),
        (
            "Which database does service use?",
            "Our service database is SQLite.",
            "Our service budget is 120.",
        ),
    ],
)
def test_subject_filter_rejects_a_different_named_attribute(question, matching, other):
    recall = Recall()
    recall.enabled = True
    recall.notes = [other, matching]
    assert recall.select(question, lambda q, notes: [0.90, 0.90]) == [(2, matching)]


@pytest.mark.parametrize(
    ("question", "matching", "other"),
    [
        ("What is the budget?", "Our budget is 430.", "Our build tool is Gradle."),
        ("Which database do we use?", "Our database is SQLite.", "Our meeting is Monday."),
    ],
)
def test_a_named_field_rejects_an_unrelated_semantic_neighbor(question, matching, other):
    recall = Recall()
    recall.enabled = True
    recall.notes = [other, matching]
    assert recall.select(question, lambda q, notes: [0.90, 0.90]) == [(2, matching)]


def test_named_subject_keeps_a_note_with_an_implicit_field():
    recall = Recall()
    recall.enabled = True
    recall.notes = ["Our service uses SQLite.", "Our travel budget is 230."]
    assert recall.select("Which database does service use?", lambda q, notes: [0.90, 0.90]) == [(1, recall.notes[0])]


@pytest.mark.parametrize(
    ("question", "matching", "other"),
    [
        ("Which database do we use?", "We use SQLite.", "Our SQLite budget is 430."),
        ("Which database do we use?", "We use MongoDB.", "We use Gradle."),
        ("我们用什么数据库？", "我们选用 PostgreSQL。", "我们使用 Gradle。"),
        ("What is our budget?", "Our spending limit is 550 dollars.", "Our build tool is Gradle."),
        ("预算是多少？", "我们最多能花500元。", "我们选用 MySQL。"),
        ("What is the service budget?", "Our service budget is 120.", "Our service uses SQLite."),
        ("What is our travel spending limit?", "Our travel budget is 450.", "Our design budget is 900."),
        ("云服务器最多能花多少钱？", "云服务器预算是800元。", "单台测试机预算是3850元。"),
    ],
)
@pytest.mark.parametrize("tied", [False, True])
def test_implicit_field_recall_checks_the_subject(monkeypatch, tmp_path, question, matching, other, tied):
    monkeypatch.setattr("freefall.chat.local_scorer", lambda *_: lambda q, notes: [0.9] * len(notes))
    sent = chat(
        monkeypatch,
        tmp_path,
        ["/recall on", other, *(["next"] * 8), question, matching, *(["next"] * 8), question],
        *(["--recall-model", str(tmp_path)] if tied else []),
    )
    assert sent[9][-1] == question
    assert matching in sent[-1][-1] and other not in sent[-1][-1]


@pytest.mark.parametrize(
    ("other", "matching", "question"),
    [
        ("A项目预算是410元。", "B项目预算是720元。", "B项目的预算是多少？"),
        ("项目甲预算是520元。", "项目乙预算是840元。", "项目乙的预算是多少？"),
        ("项目1预算是430元。", "项目2预算是640元。", "项目2预算是多少？"),
        ("甲项目数据库选用 SQLite。", "乙项目数据库选用 MySQL。", "乙项目用什么数据库？"),
        ("项目A数据库使用 MySQL。", "项目B数据库使用 SQLite。", "项目B使用哪个数据库？"),
        ("项目3数据库是 SQLite。", "项目4数据库是 MySQL。", "项目4使用什么数据库？"),
        ("Our project A budget is 410.", "Our project B budget is 720.", "What is the budget for project B?"),
        ("Our project 1 budget is 410.", "Our project 2 budget is 720.", "What is the project 2 budget?"),
        ("Our project A database is MySQL.", "Our project B database is SQLite.", "Which database does project B use?"),
        ("Our project 3 database is SQLite.", "Our project 4 database is MySQL.", "Which database does project 4 use?"),
    ],
)
def test_short_project_ids_survive_subject_matching(monkeypatch, tmp_path, other, matching, question):
    monkeypatch.setattr("freefall.chat.local_scorer", lambda *_: lambda q, notes: [0.9] * len(notes))
    sent = chat(
        monkeypatch,
        tmp_path,
        ["/recall on", other, *(["next"] * 8), question, matching, *(["next"] * 8), question],
        "--recall-model",
        str(tmp_path),
    )
    assert sent[9][-1] == question
    assert matching in sent[-1][-1] and other not in sent[-1][-1]


@pytest.mark.parametrize(
    ("statement", "question"),
    [
        ("我们的预算是310元。", "本项目的预算是多少？"),
        ("我们的预算是310元。", "项目预算是多少？"),
        ("Our budget is 310.", "What is the budget for a project?"),
        ("B项目预算是310元。", "请问，B项目预算是多少？"),
    ],
)
def test_project_questions_keep_generic_budgets_and_punctuated_ids(statement, question):
    recall = Recall()
    recall.enabled = True
    recall.retire(statement, {})
    assert recall.select(question) == [(1, statement)]


def test_purging_one_project_budget_never_substitutes_a_different_project(monkeypatch, tmp_path):
    question = "B项目的预算是多少？"
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            "A项目预算是410元。",
            "B项目预算是720元。",
            *(["next"] * 8),
            "/purge 720",
            question,
            "A项目的预算是多少？",
        ],
    )
    assert sent[-2][-1] == question
    assert "410元" in sent[-1][-1]


def test_a_question_during_pause_does_not_clear_a_saved_value():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("Our meeting is Monday.", "ok")
    history.append("next", "ok")
    history.recall.enabled = False
    history.append("Our meeting is Friday?", "no")
    history.recall.enabled = True
    assert history.recall.select("meeting") == [(1, "Our meeting is Monday.")]


def test_paused_correction_during_bulk_eviction_blocks_the_earlier_value():
    history = Conversation(max_chars=70)
    history.recall.enabled = True
    history.append("Our meeting is Monday.", "ok")
    history.recall.enabled = False
    history.append("Our meeting is Friday.", "ok")
    history.recall.enabled = True
    history.append("x" * 62, "ok")
    assert not history.recall.notes


@pytest.mark.parametrize(
    ("original", "correction", "question", "old", "new"),
    [
        ("产品例会定在周一。", "产品例会改到周五。", "产品例会是周几？", "周一", "周五"),
        ("设计团队预算是430元。", "设计团队预算调整到870元。", "设计团队预算是多少？", "430", "870"),
        (
            "订单管理系统数据库选用 PostgreSQL。",
            "订单管理系统数据库改用 SQLite。",
            "订单管理系统使用什么数据库？",
            "PostgreSQL",
            "SQLite",
        ),
        ("Our meeting is Monday.", "We moved the meeting to Friday.", "When is our meeting?", "Monday", "Friday"),
        ("Our meeting is Monday.", "Our meeting is Friday.", "When is our meeting?", "Monday", "Friday"),
        ("设计团队预算是430元。", "设计团队预算改为870元。", "设计团队预算是多少？", "430", "870"),
        ("设计团队预算是430元。", "设计团队预算改成870元。", "设计团队预算是多少？", "430", "870"),
        ("我们的项目代号是青松。", "项目代号改为海棠。", "项目代号是什么？", "青松", "海棠"),
    ],
)
def test_correction_replaces_the_earlier_note_through_chat(
    monkeypatch, tmp_path, original, correction, question, old, new
):
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            original,
            *(["next"] * 8),
            correction,
            question,
            *(["next"] * 8),
            question,
        ],
    )
    assert old not in str(sent[10]) and correction in sent[10]
    assert old not in str(sent[-1]) and new in sent[-1][-1]


@pytest.mark.parametrize("gap", [0, 8])
def test_date_correction_during_pause_respects_subject_and_consent(gap):
    history = Conversation(max_turns=2)
    history.recall.enabled = True
    history.append("产品例会定在周一。", "ok")
    history.append("财务例会定在周二。", "ok")
    for _ in range(gap):
        history.append("filler", "ok")
    history.recall.enabled = False
    history.append("产品例会改到周五。", "ok")
    history.recall.enabled = True
    for _ in range(3):
        history.append("filler", "ok")
    assert history.recall.notes == ["财务例会定在周二。"]


@pytest.mark.parametrize(
    "proposed",
    [
        "设计团队预算调整到870元吗？",
        "如果设计团队预算调整到870元，我们怎么办？",
        "设计团队预算暂不调整到870元。",
        "假如设计团队预算调整到870元。",
        "设计团队预算改为？",
        "设计团队预算调整到。",
        "设计团队预算调整到870元的话会怎样",
    ],
)
def test_proposed_changes_do_not_become_facts(proposed):
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("设计团队预算是430元。", "ok")
    history.append("next", "ok")
    history.append(proposed, "ok")
    history.append("next", "ok")
    assert history.recall.notes == ["设计团队预算是430元。"]


def test_keep_distinct_owners_and_ignore_one_off_corrections(monkeypatch, tmp_path):
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            "My meeting is Tuesday.",
            "Our meeting is Monday.",
            *(["next"] * 8),
            "/once We moved the meeting to Friday.",
            "When is our meeting?",
        ],
    )
    assert sent[-2] == ["We moved the meeting to Friday."]
    assert "Monday" in sent[-1][-1] and "Friday" not in sent[-1][-1]
    recall = Recall()
    recall.enabled = True
    for note in ("My meeting is Tuesday.", "Our meeting is Monday.", "We moved the meeting to Friday."):
        recall.retire(note, {})
    assert recall.notes == ["My meeting is Tuesday.", "We moved the meeting to Friday."]


def test_distinct_choices_by_one_owner_survive_retirement_and_reload():
    records = [
        "我们选用 PostgreSQL 作为业务数据库。",
        "我们选用 Dragonfly 做缓存。",
        "我们采用 Python 开发后端。",
        "我们采用 Vue 开发前端。",
    ]
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    for prompt in [*records, "next"]:
        history.append(prompt, "ok")
    assert history.recall.notes == records
    restored = Recall()
    restored.restore({"enabled": True, "notes": records})
    assert restored.notes == records


@pytest.mark.parametrize(
    ("original", "change", "question"),
    [
        ("库存数据库使用 MySQL。", "库存数据库改用 SQLite。", "库存数据库用什么？"),
        ("系统数据库使用 SQLite。", "系统数据库是 PostgreSQL。", "系统数据库是什么？"),
        ("订单数据库选用 MariaDB。", "订单数据库使用 MySQL。", "订单数据库使用什么？"),
        ("Our sales database is SQLite.", "Our sales database uses Postgres.", "Which database does sales use?"),
        ("Our database uses PostgreSQL 15.", "Our database uses MySQL 8.0.", "Which database do we use?"),
    ],
)
def test_database_engine_correction_through_chat(monkeypatch, tmp_path, original, change, question):
    sent = chat(
        monkeypatch,
        tmp_path,
        ["/recall on", original, *(["next"] * 8), change, question, *(["next"] * 8), question],
    )
    assert sent[9][-1] == change
    assert original not in sent[10][-1]
    assert original not in sent[-1][-1] and change in sent[-1][-1]


@pytest.mark.parametrize("question", ["Which database uses SQLite", "哪个数据库使用 MySQL", "谁的数据库是 PostgreSQL"])
def test_database_engine_question_without_punctuation_is_not_a_choice(question):
    recall = Recall()
    recall.enabled = True
    recall.retire(question, {})
    assert not recall.notes
    recall.restore({"enabled": True, "notes": [question]})
    assert not recall.notes


def test_restore_keeps_the_latest_engine_and_unrelated_uses():
    notes = [
        "Our database uses SQLite.",
        "My database uses MariaDB.",
        "Our database uses encryption.",
        "Our database uses Postgres for testing.",
        "Our service uses MySQL.",
        "Our service uses MongoDB.",
        "Our database is PostgreSQL.",
    ]
    recall = Recall()
    recall.restore({"enabled": True, "notes": notes})
    assert recall.notes == notes[1:]


def test_paused_database_change_forgets_only_the_previous_engine():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("订单数据库使用 MySQL。库存数据库使用 SQLite。", "ok")
    history.append("next", "ok")
    history.recall.enabled = False
    history.append("订单数据库使用 PostgreSQL。", "ok")
    history.recall.enabled = True
    history.append("next", "ok")
    assert history.recall.notes == ["库存数据库使用 SQLite。"]


@pytest.mark.parametrize(
    ("original", "correction", "question"),
    [
        ("设计团队预算是430元。", "更正：设计团队预算改为870元。", "设计团队预算是多少？"),
        ("库存数据库使用 MySQL。", "更正一下，库存数据库改用 SQLite。", "库存数据库用什么？"),
        ("我们的项目代号是青松。", "不对，项目代号改为海棠。", "项目代号是什么？"),
        ("办公地点定在苏州。", "更正：办公地点改到杭州。", "办公地点在哪里？"),
        ("Our meeting is Monday.", "Actually, we moved the meeting to Friday.", "When is our meeting?"),
        (
            "Our inventory database is SQLite.",
            "Correction: our inventory database uses PostgreSQL.",
            "Which database does inventory use?",
        ),
        ("My travel budget is 430.", "Actually, my travel budget is 600.", "What is my travel budget?"),
        (
            "Our meeting location is Lisbon.",
            "Correction: our meeting location is Rome.",
            "What is our meeting location?",
        ),
    ],
)
def test_correction_prefix_is_not_part_of_the_field(monkeypatch, tmp_path, original, correction, question):
    sent = chat(
        monkeypatch,
        tmp_path,
        ["/recall on", original, *(["next"] * 8), correction, question, *(["next"] * 8), question],
    )
    assert sent[9][-1] == correction
    assert original not in str(sent[10])
    assert original not in str(sent[-1]) and correction in sent[-1][-1]


def test_prefixed_correction_respects_pause_and_keeps_other_fields():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("产品例会定在周一。财务例会定在周二。", "ok")
    history.append("next", "ok")
    history.recall.enabled = False
    history.append("更正一下：产品例会改到周五。", "ok")
    history.recall.enabled = True
    history.append("next", "ok")
    assert history.recall.notes == ["财务例会定在周二。"]


def test_restore_keeps_independent_prefixed_corrections_and_ignores_proposals():
    notes = [
        "设计团队预算是430元。",
        "更正：设计团队预算改为870元。",
        "更正：库存数据库改用 SQLite。",
        "Actually, if our meeting is Friday, let me know.",
    ]
    recall = Recall()
    recall.restore({"enabled": True, "notes": notes})
    assert recall.notes == notes[1:3]
    recall.retire("更正：如果设计团队预算改为900元。", {})
    recall.supersede("库存数据库")
    assert recall.notes == [notes[1]]


def test_prefixed_corrections_preserve_short_service_ids_and_respect_pins():
    recall = Recall()
    recall.enabled = True
    recall.retire("Correction: our service B database is SQLite.", {})
    recall.retire("Correction: our service A database is MySQL.", {})
    assert recall.select("Which database does service B use?") == [(1, recall.notes[0])]
    recall.retire("Actually, our build uses Gradle.", {"build": "Maven"})
    assert len(recall.notes) == 2


def test_correct_multiple_fields_without_losing_an_unrelated_statement():
    history = Conversation(max_turns=2)
    history.recall.enabled = True
    history.append("产品例会定在周一。财务例会定在周二。", "ok")
    history.append("设计团队预算是430元。", "ok")
    history.append("产品例会改到周五。设计团队预算调整到870元。", "ok")
    assert history.recall.notes == ["财务例会定在周二。"]
    history.append("next", "ok")
    history.append("next", "ok")
    assert history.recall.notes == ["财务例会定在周二。", "产品例会改到周五。", "设计团队预算调整到870元。"]


def test_reschedule_only_replaces_the_matching_meeting():
    recall = Recall()
    recall.enabled = True
    recall.retire("Our meeting is Monday.", {})
    recall.retire("Our planning meeting is Wednesday.", {})
    recall.retire("We rescheduled our meeting to Friday.", {})
    assert recall.notes == ["Our planning meeting is Wednesday.", "We rescheduled our meeting to Friday."]


def test_restore_reconciles_earlier_conflicting_wordings_in_order():
    recall = Recall()
    recall.restore(
        {
            "enabled": True,
            "notes": ["设计团队预算是430元。", "研发团队预算是510元。", "设计团队预算调整到870元。"],
        }
    )
    assert recall.notes == ["研发团队预算是510元。", "设计团队预算调整到870元。"]


def test_failed_reschedule_does_not_commit_or_send_the_superseded_note():
    import asyncio

    from freefall.chat import reply
    from freefall.providers import ProviderError

    class Interrupted(FakeProvider):
        async def stream(self, messages, **kwargs):
            self.calls.append({"messages": messages})
            yield "partial"
            raise ProviderError("stream interrupted")

    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("Our meeting is Monday.", "ok")
    history.append("next", "ok")
    provider = Interrupted()
    with pytest.raises(ProviderError):
        asyncio.run(reply(provider, history, "We moved the meeting to Friday.", lambda chunk: None))
    assert "Monday" not in provider.calls[0]["messages"][-1].content
    assert history.recall.notes == ["Our meeting is Monday."]
    assert history.turns == (("next", "ok"),)


@pytest.mark.parametrize("reverse", [False, True])
def test_two_english_facts_survive_independent_correction(monkeypatch, tmp_path, reverse):
    billing = "Our billing database is Postgres."
    inventory = "Our inventory database is SQLite."
    question = "Which database does inventory use?"
    prompt = f"{inventory} {billing}" if reverse else f"{billing} {inventory}"
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            prompt,
            *(["next"] * 8),
            question,
            "Our billing database is MariaDB.",
            *(["next"] * 8),
            question,
            "Which database does billing use?",
        ],
    )
    for request in (sent[9], sent[-2]):
        assert inventory in request[-1]
        assert "Postgres" not in str(request)
    assert "MariaDB" in sent[-1][-1] and "Postgres" not in str(sent[-1])


def test_two_sentences_can_update_a_field_without_saving_a_question():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("Our meeting is Monday. What is the budget?", "ok")
    history.append("next", "ok")
    assert history.recall.notes == ["Our meeting is Monday."]
    history.append("Our budget is 12.50. We moved the meeting to Friday.", "ok")
    assert history.recall.notes == []
    history.append("next", "ok")
    assert history.recall.notes == ["Our budget is 12.50.", "We moved the meeting to Friday."]


def test_reload_separates_combined_notes_before_resolving_newer_facts():
    recall = Recall()
    recall.restore(
        {
            "enabled": True,
            "notes": [
                "My contact is Dr. Li. Our build uses v1.2.3. Our meeting is Monday.",
                "We moved the meeting to Friday.",
            ],
        }
    )
    assert recall.notes == ["My contact is Dr. Li.", "Our build uses v1.2.3.", "We moved the meeting to Friday."]


def test_combined_legacy_notes_stay_bounded_and_retain_newest_fields():
    recall = Recall()
    recall.restore(
        {
            "enabled": True,
            "notes": [f"Our project {i} is blue. Our client {i} is green." for i in range(MAX_NOTES)],
        }
    )
    assert len(recall.notes) == MAX_NOTES
    assert recall.notes[0] == f"Our project {MAX_NOTES // 2} is blue."
    assert recall.notes[-1] == f"Our client {MAX_NOTES - 1} is green."


def test_periods_in_examples_and_versions_are_not_field_boundaries():
    recall = Recall()
    recall.enabled = True
    notes = ["We use e.g. the v3.12 image from build.example.org.", "My contact is Dr. I. Chen."]
    for note in notes:
        recall.retire(note, {})
    assert recall.notes == notes
    recall.retire("Our budget is 4.50. Our budget is 5.25.", {})
    assert recall.notes == [*notes, "Our budget is 5.25."]


def test_paused_multi_fact_update_does_not_learn_replacement_or_drop_other_note():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("Our meeting is Monday. Our build tool is Gradle.", "ok")
    history.append("next", "ok")
    history.recall.enabled = False
    history.append("Our status is green. We moved the meeting to Friday.", "ok")
    history.recall.enabled = True
    history.append("next", "ok")
    assert history.recall.notes == ["Our build tool is Gradle."]


@pytest.mark.parametrize(
    ("statement", "question"),
    [
        ("产品例会定在周一。", "产品例会是周几"),
        ("设计团队预算是430元。", "设计团队预算是多少"),
        ("发布会定在周三。", "发布会定在哪天"),
        ("验收时间定在下午三点。", "验收时间是几点"),
        ("订单数据库选用 SQLite。", "订单数据库选用哪种"),
        ("项目负责人是林舟。", "项目负责人是谁"),
        ("交付日期定在11月17日。", "交付日期是几号"),
        ("我们的办公地点是杭州。", "办公地点是哪里"),
        ("测试机预算是3850元。", "测试机预算是多少钱"),
        ("财务周会定于下周二。", "财务周会改到哪一天"),
    ],
)
def test_chinese_question_without_a_question_mark_keeps_the_answer(monkeypatch, tmp_path, statement, question):
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            statement,
            *(["next"] * 8),
            question,
            *(["next"] * 8),
            question + "？",
        ],
    )
    for request in (sent[9], sent[-1]):
        assert statement in request[-1]
    assert sent[-1][-1].count(question) == 1  # The question itself was never stored as a fact.


@pytest.mark.parametrize(
    ("question", "matching", "other"),
    [
        ("地点是哪里？", "我们的地点定在杭州。", "会议地点定在苏州。"),
        ("我们的地点在哪儿？", "我们的地点定在北京。", "我们的办公地点是天津。"),
        ("地点在哪", "我们的地点定在武汉。", "培训地点定在深圳。"),
        ("请问，地点定在哪里？", "我们的地点定在长沙。", "发货地点定在广州。"),
        ("What is our location?", "Our location is Zurich.", "Our meeting location is Vienna."),
        ("What's the location?", "The location is Perth.", "The delivery location is Sydney."),
        ("会议地点在哪里？", "会议地点定在苏州。", "我们的地点定在杭州。"),
        ("办公地点是哪里", "我们的办公地点是天津。", "会议地点定在杭州。"),
        ("培训地点定在哪儿？", "培训地点定在厦门。", "面试地点定在福州。"),
        ("发货地点在哪里？", "发货地点定在武汉。", "收货地点定在广州。"),
        ("What is our meeting location?", "Our meeting location is Vienna.", "Our office location is Zurich."),
        ("What is the location of the meeting?", "Our meeting location is Vienna.", "Our location is Zurich."),
    ],
)
@pytest.mark.parametrize("tied", [False, True])
def test_location_questions_keep_their_own_scope(monkeypatch, tmp_path, question, matching, other, tied):
    monkeypatch.setattr("freefall.chat.local_scorer", lambda *_: lambda q, notes: [0.9] * len(notes))
    for notes in ([other], [matching], [matching, other], [other, matching]):
        sent = chat(
            monkeypatch,
            tmp_path,
            ["/recall on", *notes, *(["next"] * 8), question],
            *(["--recall-model", str(tmp_path)] if tied else []),
        )
        prompt = sent[-1][-1]
        assert other not in prompt
        if matching in notes:
            assert matching in prompt
        else:
            assert prompt == question


@pytest.mark.parametrize("remove", ["/unpin 地点", "/purge 宁波"])
def test_unpinning_location_does_not_promote_meeting_location(monkeypatch, tmp_path, capsys, remove):
    monkeypatch.setattr("freefall.chat.local_scorer", lambda *_: lambda q, notes: [0.9] * len(notes))
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            "我们的地点定在杭州。会议地点定在苏州。",
            "/remember 地点=宁波",
            remove,
            *(["next"] * 8),
            "/recall 地点是哪里？",
            "地点是哪里？",
            "会议地点在哪里？",
        ],
        "--recall-model",
        str(tmp_path),
    )
    assert "苏州" not in capsys.readouterr().out
    assert sent[-2][-1] == "地点是哪里？"
    assert "会议地点定在苏州。" in sent[-1][-1]


def test_location_scope_preserves_owner_and_implicit_meeting_questions():
    recall = Recall()
    recall.enabled = True
    recall.notes = ["My location is Perth.", "Our location is Rome.", "Our meeting is in Vienna."]
    assert recall.select("What is my location?") == [(1, recall.notes[0])]
    assert recall.select("What is our meeting location?") == [(3, recall.notes[2])]
    assert recall.select("Where is our meeting?") == [(3, recall.notes[2])]
    recall.notes = ["Our meeting is at 10:30.", "Our meeting is Monday."]
    assert not recall.select("What is our meeting location?", lambda *_: [0.9, 0.9])


def test_short_location_followup_cannot_replace_the_answer():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("我们的地点在杭州。", "ok")
    history.append("next", "ok")
    history.append("我们的地点在哪", "ok")
    history.append("next", "ok")
    assert history.recall.select("地点是哪里？") == [(1, "我们的地点在杭州。")]


def test_question_while_paused_does_not_invalidate_a_real_correction():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("产品例会定在周一。", "ok")
    history.append("next", "ok")
    history.append("产品例会改到周四。", "ok")
    history.append("next", "ok")
    history.recall.enabled = False
    history.append("产品例会改到哪天。", "ok")
    history.recall.enabled = True
    history.append("next", "ok")
    assert history.recall.notes == ["产品例会改到周四。"]


def test_unanswered_question_is_not_an_earlier_note():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.append("项目负责人是谁", "unknown")
    history.append("next", "ok")
    assert not history.recall.notes


def test_restore_skips_old_question_and_keeps_independent_facts():
    recall = Recall()
    recall.restore({"enabled": True, "notes": ["设计团队预算是430元。", "设计团队预算是多少", "项目代号是哪吒。"]})
    assert recall.notes == ["设计团队预算是430元。", "项目代号是哪吒。"]


@pytest.mark.parametrize(
    "statement", ["项目负责人是小周。", "项目代号是哪吒。", "团队预算是几百元。", "时间定在周五。"]
)
def test_concrete_statement_survives_chinese_question_filter(statement):
    recall = Recall()
    recall.enabled = True
    recall.retire(statement, {})
    assert recall.notes == [statement]
    recall.restore({"enabled": True, "notes": [statement]})
    assert recall.notes == [statement]


@pytest.mark.parametrize(
    ("personal", "shared", "mine", "ours"),
    [
        ("My meeting is Monday.", "Our meeting is Tuesday.", "When is my meeting?", "When is our meeting?"),
        ("我的例会定在周三。", "我们的例会定在周四。", "我的例会是周几？", "我们的例会是周几？"),
        (
            "My travel budget is 430.",
            "Our travel budget is 870.",
            "What is my travel budget?",
            "What is our travel budget?",
        ),
        ("我的差旅预算是430元。", "我们的差旅预算是870元。", "我的差旅预算是多少？", "我们的差旅预算是多少？"),
        (
            "My database is Postgres.",
            "Our database is SQLite.",
            "Which database do I use?",
            "Which database do we use?",
        ),
        ("我的项目代号是山楂。", "我们的项目代号是榴莲。", "我的项目代号是什么？", "我们的项目代号是什么？"),
    ],
)
@pytest.mark.parametrize("tied", [False, True])
def test_personal_and_shared_questions_keep_earlier_notes_separate(
    monkeypatch, tmp_path, personal, shared, mine, ours, tied
):
    def scorer(path, warn):
        return lambda question, notes: [0.9] * len(notes)

    monkeypatch.setattr("freefall.chat.local_scorer", scorer)
    options = ["--recall-model", str(tmp_path)] if tied else []
    for notes in ([personal], [shared], [personal, shared], [shared, personal]):
        sent = chat(monkeypatch, tmp_path, ["/recall on", *notes, *(["next"] * 8), mine, ours], *options)
        for prompt, wanted, other in ((sent[-2][-1], personal, shared), (sent[-1][-1], shared, personal)):
            assert other not in prompt
            assert (wanted in prompt) == (wanted in notes)


def test_rescheduling_my_meeting_does_not_supply_a_date_for_our_meeting():
    recall = Recall()
    recall.enabled = True
    recall.retire("I rescheduled the meeting to Friday.", {})
    recall.retire("We moved the meeting to Sunday.", {})
    assert recall.select("When is my meeting?") == [(1, "I rescheduled the meeting to Friday.")]
    assert recall.select("When is our meeting?") == [(2, "We moved the meeting to Sunday.")]


def test_unqualified_and_comparison_questions_can_still_see_both_notes():
    recall = Recall()
    recall.enabled = True
    recall.retire("My budget is 430.", {})
    recall.retire("Our budget is 870.", {})
    for question in ("What is the budget?", "How do my budget and our budget compare?"):
        assert {note for _, note in recall.select(question)} == set(recall.notes)


def test_possessive_takes_priority_over_the_person_making_the_change():
    recall = Recall()
    recall.enabled = True
    recall.retire("I rescheduled our meeting to Monday.", {})
    recall.retire("We moved my meeting to Friday.", {})
    assert recall.select("When is our meeting?") == [(1, "I rescheduled our meeting to Monday.")]
    assert recall.select("When is my meeting?") == [(2, "We moved my meeting to Friday.")]


def test_neutral_description_is_still_available_for_both_owners():
    recall = Recall()
    recall.enabled = True
    recall.retire("The meeting is Monday.", {})
    for question in ("When is our meeting?", "When is my meeting?"):
        assert recall.select(question) == [(1, "The meeting is Monday.")]


@pytest.mark.parametrize(
    ("personal", "shared", "mine", "ours"),
    [
        (
            "My meeting is at our office.",
            "Our meeting is at my house.",
            "Where is my meeting?",
            "Where is our meeting?",
        ),
        ("我使用 SQLite 数据库。", "我们使用 PostgreSQL 数据库。", "我用什么数据库？", "我们用什么数据库？"),
    ],
)
def test_owner_comes_from_the_subject_even_when_the_value_mentions_someone_else(personal, shared, mine, ours):
    recall = Recall()
    recall.enabled = True
    recall.retire(personal, {})
    recall.retire(shared, {})
    for question, expected in ((mine, personal), (ours, shared)):
        assert [note for _, note in recall.select(question, lambda q, notes: [0.9] * len(notes))] == [expected]


@pytest.mark.parametrize(
    ("name", "other", "replaced", "question"),
    [
        ("age", "Our storage is Glacier.", "Our age is 21.", "What is our storage?"),
        ("region", "Our backup region is Dublin.", "Our region is Kyoto.", "What is our backup region?"),
        ("color", "Our codename is Color.", "Our color is Blue.", "What is our codename?"),
        ("项目", "项目负责人是林舟。", "我们的项目是北斗。", "项目负责人是谁？"),
        ("预算", "设计团队预算是430元。", "预算是870元。", "设计团队预算是多少？"),
        ("代号", "客户代号是牡丹。", "代号是青松。", "客户代号是什么？"),
    ],
)
@pytest.mark.parametrize("pin_first", [False, True])
def test_pins_replace_only_the_named_field(monkeypatch, tmp_path, name, other, replaced, question, pin_first):
    pin = [f"/remember {name}=new"]
    lines = [other, replaced, *(["next"] * 8)]
    commands = pin + lines if pin_first else lines + pin
    sent = chat(monkeypatch, tmp_path, ["/recall on", *commands, f"/unpin {name}", question])
    assert other in sent[-1][-1]
    assert replaced not in sent[-1][-1]


@pytest.mark.parametrize("pin_first", [False, True])
def test_explicit_pin_honors_the_owner_of_a_rescheduled_meeting(pin_first):
    recall = Recall()
    recall.enabled = True
    pins = {"OUR meeting": "Saturday"}
    for note in ("I moved the meeting to Monday.", "We moved the meeting to Friday."):
        recall.retire(note, pins if pin_first else {})
    if not pin_first:
        recall.supersede("OUR meeting")
    assert recall.notes == ["I moved the meeting to Monday."]


def test_pin_names_inside_unstructured_statements_do_not_remove_them():
    recall = Recall()
    recall.enabled = True
    recall.retire("We use a storage layer.", {"age": "21"})
    recall.supersede("age")
    assert recall.notes == ["We use a storage layer."]


def test_reloading_a_pin_reconciles_a_rescheduled_note_without_erasing_personal_plans():
    topic = Conversation()
    topic.pins.put("our meeting", "Friday")
    topic.restore_recall(
        {"enabled": True, "notes": ["My meeting is Tuesday.", "We moved the meeting to Thursday."]}, []
    )
    assert topic.recall.notes == ["My meeting is Tuesday."]


@pytest.mark.parametrize(
    ("pin", "matching", "unrelated"),
    [
        ("my budget", "My budget is 430.", "Our budget is 710."),
        ("我们的预算", "我们的预算是430元。", "我的预算是710元。"),
        ("database", "Our database uses SQLite.", "Our inventory database uses Postgres."),
        ("age", "The age is 21.", "The storage is Azure."),
        ("订单数据库", "订单数据库使用 SQLite。", "库存数据库使用 MySQL。"),
        ("数据库", "我们的数据库使用 SQLite。", "库存数据库使用 MySQL。"),
    ],
)
def test_pin_matching_respects_qualified_fields(pin, matching, unrelated):
    recall = Recall()
    recall.enabled = True
    recall.notes = [matching, unrelated]
    recall.supersede(pin)
    assert recall.notes == [unrelated]


def test_pin_with_empty_normalized_name_does_not_suppress_every_note():
    history = Conversation(max_turns=1)
    history.recall.enabled = True
    history.pins.put("的", "example")
    history.append("我们的项目代号是桔梗。", "ok")
    history.append("next", "ok")
    assert history.recall.notes == ["我们的项目代号是桔梗。"]


@pytest.mark.parametrize("remove", ["/unpin meeting", "/purge Friday"])
@pytest.mark.parametrize("pin_first", [True, False])
def test_unpin_before_eviction_does_not_revive_a_replaced_fact(monkeypatch, tmp_path, remove, pin_first):
    statement = "Our meeting is Monday. Our database is Redis."
    pin = "/remember meeting=Friday"
    turns = [pin, statement] if pin_first else [statement, pin]
    sent = chat(
        monkeypatch,
        tmp_path,
        [
            "/recall on",
            *turns,
            remove,
            *(["next"] * 8),
            "When is our meeting?",
            "Which database do we use?",
            "Our meeting is Thursday.",
            *(["next"] * 8),
            "When is our meeting?",
        ],
    )
    assert sent[1][0] == statement  # Unpin keeps the transcript.
    assert sent[9][-1] == "When is our meeting?"
    assert "Redis" in sent[10][-1]
    assert "Thursday" in sent[-1][-1]


def test_unpin_during_pause_undo_and_bulk_retirement_preserve_other_sentences():
    history = Conversation(max_chars=130)
    history.recall.enabled = True
    history.append("预算是1000元。设计团队预算是430元。", "ok")
    history.append("Our meeting is Monday. Our build tool is Gradle.", "ok")
    history.recall.enabled = False
    for name in ("预算", "meeting"):
        history.pins.put(name, "temporary")
    history.purge("temporary")
    history.append("next", "ok")
    history.undo()
    history.recall.enabled = True
    history.append("x" * 125, "ok")
    assert history.recall.notes == ["设计团队预算是430元。", "Our build tool is Gradle."]
