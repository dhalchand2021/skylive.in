"""Brackets in a transcript are speech unless they name non-speech.

A recognizer writes what it did not hear as bracketed words ("[BLANK_AUDIO]",
"(coughs)", "*laughs*"), so clean_transcript used to drop every bracketed
group. People dictate brackets too, and dropping those changes the request the
planner gets: "translate (hello)" arrived as "translate", "book a table for two
(2) people" as "book a table for two people", "search for (2024) revenue" as
"search for revenue".

A group is now dropped only when it names non-speech, and a group carrying a
digit is kept whatever else it says. Anything the annotation list does not know
is kept on purpose: an annotation the planner reads is noise it can ignore, a
word dropped here is a word the user said.
"""

import asyncio
import json

import pytest

from freefall.audio.utterance import clean_transcript, is_stop
from freefall.config import Config
from freefall.server import session as session_mod
from freefall.server.session import HEADER, Session

from test_server import frame


@pytest.mark.parametrize(
    "text",
    [
        "search for (2024) revenue",
        "translate (hello)",
        "email (draft) to Bob",
        "open [beta] settings",
        "book a table for two (2) people",
        "set a timer for 5 (five) minutes",
        "send the report (final version)",
        "queue (track 2) next",
        "call mom (please)",
        "(music 2) is my playlist",
    ],
)
def test_a_dictated_bracket_is_part_of_the_request(text):
    assert clean_transcript(text) == text


@pytest.mark.parametrize("pair", ["[]", "()", "（）", "［］", "【】"])
def test_every_bracket_pair_drops_a_bare_annotation(pair):
    opening, closing = pair
    assert clean_transcript(f"open the door {opening}music{closing} please") == "open the door please"


@pytest.mark.parametrize("pair", ["[]", "()", "（）", "［］", "【】"])
def test_every_bracket_pair_keeps_a_dictated_phrase(pair):
    opening, closing = pair
    text = f"play the music {opening}tomorrow{closing}"
    assert clean_transcript(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "[play the music tomorrow]",
        "(play the music tomorrow)",
        "tell me about (the music theory)",
        "book the band (and their music) now",
    ],
)
def test_a_phrase_that_mentions_a_sound_keeps_its_words(text):
    """One annotation word is not enough to drop a group: the whole phrase is
    what the user said."""
    assert clean_transcript(text) == text


@pytest.mark.parametrize("text", ["play [music) tomorrow", "play (music] tomorrow", "play 【music) tomorrow"])
def test_a_mismatched_pair_is_left_as_text(text):
    """A group only counts as bracketed when the pair matches; a half bracket is
    a character the user said."""
    assert clean_transcript(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "[BLANK_AUDIO]",
        " [ Silence ] ",
        "(coughing)",
        "(coughs)",
        "(upbeat music)",
        "*laughs*",
        "*cough*",
        "[gunshot]",
        "(sighs)",
        "♪ ♪",
        "（音楽）",
        "［雑音］",
        "【拍手】",
        "()",
        "[ ]",
        "",
        None,
    ],
)
def test_an_annotation_carries_no_words(text):
    assert clean_transcript(text) == ""


def test_an_annotation_beside_speech_leaves_the_speech():
    assert clean_transcript(" Open the notes. [BLANK_AUDIO]") == "Open the notes."
    assert clean_transcript("（音楽） メモを開く。") == "メモを開く。"
    assert clean_transcript("(coughs) translate (hello)") == "translate (hello)"


def test_a_two_word_group_that_names_a_sound_is_an_annotation():
    """The two-word rule is what makes "(upbeat music)" an annotation, and it
    cannot tell "upbeat" from "the": a dictated "(the music)" is dropped with it.
    Written down here so the trade is a choice rather than a surprise; a group of
    three words or more that mentions a sound keeps every word."""
    assert clean_transcript("(the music)") == ""
    assert clean_transcript("play (the music) now") == "play now"
    assert clean_transcript("(the music theory)") == "(the music theory)"


def test_an_annotation_is_not_a_stop_word():
    # "" is what a recording of nothing but noise becomes: no request, and no
    # stop either (the brain would pause the session for a cough).
    assert not is_stop("[BLANK_AUDIO]")
    assert not is_stop("(coughs)")


def test_the_planner_gets_the_words_the_user_said(monkeypatch):
    """The same text reaches the task, brackets and all (through listen)."""

    class STT:
        name = "fake:dictation"

        async def transcribe(self, pcm, rate):
            return "translate (hello)"

    monkeypatch.setattr(session_mod, "make_stt", lambda *_a, **_k: STT())
    ws = type("WS", (), {"sent": [], "send": None})()

    async def send(raw):
        ws.sent.append(json.loads(raw))

    ws.send = send
    s = Session(Config(provider="fake", decider="fake", stt="fake:dictation"), ws)

    async def run():
        s.media(frame())
        await asyncio.sleep(0)
        await s.receive(HEADER.pack(2, 0.1, 1) + b"\x00\x10\x00\xf0" * 8000)
        await s.receive('{"type": "input.audio.end", "data": {}}')
        await s.transcription
        titles = [t.title for t in s.tasks.list()]
        await s.close()
        return titles

    assert asyncio.run(run()) == ["translate (hello)"]
