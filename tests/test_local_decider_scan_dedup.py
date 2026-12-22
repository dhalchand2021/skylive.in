"""The offline risk check must not scan the same reading more than once.

Plain ASCII (and most other text) has no combining marks for
``strip_marks`` to remove and no lookalike characters for
``_LOOKALIKES`` to replace. Its four logical readings used to be the same
string, so the same regular expressions ran four times.
"""

from freefall.decide import local


def _count_matches(monkeypatch):
    calls = []
    match = local._match

    def counted(text):
        calls.append(text)
        return match(text)

    monkeypatch.setattr(local, "_match", counted)
    return calls


def test_plain_text_scans_one_reading_only(monkeypatch):
    calls = _count_matches(monkeypatch)
    assert local.risky("Please open the report and summarize it.") is False
    assert len(calls) == 1


def test_plain_text_with_risk_word_still_matches(monkeypatch):
    calls = _count_matches(monkeypatch)
    assert local.risky("Delete the draft") is True
    assert len(calls) == 1


def test_lookalike_reading_is_scanned_when_it_differs(monkeypatch):
    calls = _count_matches(monkeypatch)
    assert local.risky("ѕend") is True
    assert "send" in calls


def test_reading_already_scanned_as_a_translation_is_not_repeated(monkeypatch):
    calls = _count_matches(monkeypatch)
    # The marks-stripped reading ("еend") translates to the same Latin
    # lookalike string ("eend") as the original reading.
    assert local.risky("ёend") is False
    assert len(calls) == len(set(calls))


def test_combining_mark_reading_still_matches():
    assert local.risky("submi\u0307t") is True


def test_accented_safe_word_is_not_flagged():
    # "pagó" (was paid) becomes "pago" after stripping marks, but the marked
    # reading is kept separate so a safe word is not read as a payment.
    assert local.risky("pagó") is False
